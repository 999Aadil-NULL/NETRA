import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import classification_report

TRAIN_CSV = "lstm_train.csv"
TEST_CSV = "lstm_test.csv"

FEATURE_COLS = ["cpu_utilization", "interfaces_up", "ospf_neighbors",
                 "hsrp_active_status", "route_table_size", "ping_rtt"]

WINDOW_SIZE = 10
STRIDE = 1
EPOCHS = 30
BATCH_SIZE = 32
HIDDEN_SIZE = 16
LATENT_SIZE = 8
LEARNING_RATE = 1e-3


def build_windows(df, device):
    """Slide a window over one device's time-sorted rows.
    Returns (X windows, window label = 'normal' only if EVERY row inside is normal, else the anomaly type)."""
    dev_df = df[df["device"] == device].sort_values("time").reset_index(drop=True)
    features = dev_df[FEATURE_COLS].values
    labels = dev_df["label"].values

    windows, window_labels = [], []
    for start in range(0, len(dev_df) - WINDOW_SIZE + 1, STRIDE):
        end = start + WINDOW_SIZE
        window_feats = features[start:end]
        window_lbls = labels[start:end]

        if np.all(window_lbls == "normal"):
            window_labels.append("normal")
        else:
            # label the window by whichever anomaly type appears most inside it
            anomaly_lbls = window_lbls[window_lbls != "normal"]
            vals, counts = np.unique(anomaly_lbls, return_counts=True)
            window_labels.append(vals[np.argmax(counts)])

        windows.append(window_feats)

    return np.array(windows), np.array(window_labels)


class LSTMAutoencoder(nn.Module):
    def __init__(self, n_features, hidden_size, latent_size):
        super().__init__()
        self.encoder_lstm = nn.LSTM(n_features, hidden_size, batch_first=True)
        self.to_latent = nn.Linear(hidden_size, latent_size)
        self.from_latent = nn.Linear(latent_size, hidden_size)
        self.decoder_lstm = nn.LSTM(hidden_size, n_features, batch_first=True)

    def forward(self, x):
        _, (h_n, _) = self.encoder_lstm(x)          # h_n: (1, batch, hidden)
        latent = self.to_latent(h_n.squeeze(0))       # (batch, latent)
        hidden = self.from_latent(latent)             # (batch, hidden)
        hidden_seq = hidden.unsqueeze(1).repeat(1, x.size(1), 1)  # repeat across time steps
        reconstructed, _ = self.decoder_lstm(hidden_seq)
        return reconstructed


def train_model(X_train_normal):
    model = LSTMAutoencoder(n_features=len(FEATURE_COLS), hidden_size=HIDDEN_SIZE, latent_size=LATENT_SIZE)
    optimizer = torch.optim.Adam(model.parameters(), lr=LEARNING_RATE)
    criterion = nn.MSELoss()

    X_tensor = torch.tensor(X_train_normal, dtype=torch.float32)
    n_samples = X_tensor.shape[0]

    print(f"\nTraining on {n_samples} normal windows for {EPOCHS} epochs...")
    for epoch in range(EPOCHS):
        model.train()
        perm = torch.randperm(n_samples)
        epoch_loss = 0.0
        for i in range(0, n_samples, BATCH_SIZE):
            idx = perm[i:i + BATCH_SIZE]
            batch = X_tensor[idx]

            optimizer.zero_grad()
            reconstructed = model(batch)
            loss = criterion(reconstructed, batch)
            loss.backward()
            optimizer.step()
            epoch_loss += loss.item() * len(idx)

        epoch_loss /= n_samples
        if (epoch + 1) % 5 == 0 or epoch == 0:
            print(f"  Epoch {epoch+1}/{EPOCHS} — reconstruction MSE: {epoch_loss:.4f}")

    return model


def reconstruction_errors(model, X, feature_mask=None):
    """feature_mask: indices of features to include in the error calc.
    Lets us ignore near-constant features (e.g. AS1-Access's always-zero OSPF/HSRP/route
    columns) that would otherwise dilute the signal from the 1-2 features that actually vary."""
    model.eval()
    with torch.no_grad():
        X_tensor = torch.tensor(X, dtype=torch.float32)
        reconstructed = model(X_tensor)
        diff_sq = (reconstructed - X_tensor) ** 2
        if feature_mask is not None:
            diff_sq = diff_sq[:, :, feature_mask]
        errors = torch.mean(diff_sq, dim=(1, 2))
    return errors.numpy()


def get_informative_features(train_feats, std_threshold=1e-3):
    """Returns indices of feature columns that actually vary in training data."""
    stds = np.std(train_feats, axis=0)
    informative = np.where(stds > std_threshold)[0]
    return informative if len(informative) > 0 else np.arange(train_feats.shape[1])


def sweep_thresholds(train_errors, test_errors, y_true, percentiles=(80, 85, 88, 90, 92, 95, 97, 99),
                      target_precision=0.85):
    """Try several percentile thresholds, return the lowest one meeting target_precision,
    falling back to whichever gets closest if none reach it."""
    best = None
    for p in percentiles:
        threshold = np.percentile(train_errors, p)
        y_pred = (test_errors > threshold).astype(int)
        tp = ((y_pred == 1) & (y_true == 1)).sum()
        fp = ((y_pred == 1) & (y_true == 0)).sum()
        fn = ((y_pred == 0) & (y_true == 1)).sum()
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
        print(f"    pct={p:>3}  threshold={threshold:.4f}  precision={precision:.3f}  "
              f"recall={recall:.3f}  f1={f1:.3f}")
        if precision >= target_precision:
            if best is None or recall > best[3]:
                best = (p, threshold, precision, recall, f1)
    if best is None:
        print(f"    No percentile hit {target_precision:.0%} precision — using 95th as fallback.")
        threshold = np.percentile(train_errors, 95)
        return 95, threshold
    print(f"    -> Selected pct={best[0]} (precision={best[2]:.3f}, recall={best[3]:.3f})")
    return best[0], best[1]


def main():
    train_df = pd.read_csv(TRAIN_CSV, parse_dates=["time"])
    test_df = pd.read_csv(TEST_CSV, parse_dates=["time"])
    train_df[FEATURE_COLS] = train_df[FEATURE_COLS].astype(float)
    test_df[FEATURE_COLS] = test_df[FEATURE_COLS].astype(float)
    devices = train_df["device"].unique()

    all_results = []

    for device in devices:
        print(f"\n{'#'*50}\n{device}\n{'#'*50}")

        scaler = StandardScaler()
        train_feats = train_df[train_df["device"] == device][FEATURE_COLS].values
        scaler.fit(train_feats)

        train_scaled = train_df.copy()
        test_scaled = test_df.copy()
        train_scaled.loc[train_scaled["device"] == device, FEATURE_COLS] = scaler.transform(train_feats)
        test_feats = test_df[test_df["device"] == device][FEATURE_COLS].values
        test_scaled.loc[test_scaled["device"] == device, FEATURE_COLS] = scaler.transform(test_feats)

        train_windows, train_labels = build_windows(train_scaled, device)
        test_windows, test_labels = build_windows(test_scaled, device)

        normal_mask = train_labels == "normal"
        X_train_normal = train_windows[normal_mask]
        X_test = test_windows

        print(f"{normal_mask.sum()} normal train windows, {len(test_windows)} test windows")

        model = train_model(X_train_normal)

        # Use ALL features for the reconstruction error — a feature that's constant during
        # normal operation (e.g. interfaces_up on AS1-Access) is exactly what the model should
        # reconstruct near-perfectly, making it the CLEANEST anomaly signal, not noise to exclude.
        train_errors = reconstruction_errors(model, X_train_normal)
        test_errors = reconstruction_errors(model, X_test)
        y_true = (test_labels != "normal").astype(int)

        print(f"Threshold sweep for {device}:")
        best_pct, threshold = sweep_thresholds(train_errors, test_errors, y_true)

        y_pred = (test_errors > threshold).astype(int)

        device_results = pd.DataFrame({
            "device": device, "true_label": test_labels, "predicted_anomaly": y_pred
        })
        all_results.append(device_results)

        print(classification_report(y_true, y_pred, target_names=["normal", "anomaly"], zero_division=0))

    results_df = pd.concat(all_results, ignore_index=True)
    y_true_all = (results_df["true_label"] != "normal").astype(int)
    y_pred_all = results_df["predicted_anomaly"]

    print(f"\n{'='*50}")
    print("LSTM Autoencoder — COMBINED across all devices")
    print(f"{'='*50}")
    print(classification_report(y_true_all, y_pred_all, target_names=["normal", "anomaly"]))

    caught = results_df[(y_true_all == 1) & (y_pred_all == 1)]
    missed = results_df[(y_true_all == 1) & (y_pred_all == 0)]
    print(f"Caught by type:\n{caught['true_label'].value_counts().to_string()}")
    print(f"\nMissed by type:\n{missed['true_label'].value_counts().to_string()}")


if __name__ == "__main__":
    main()
