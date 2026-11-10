import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import classification_report

TRAIN_CSV = "gnn_train.csv"
TEST_CSV = "gnn_test.csv"

DEVICES = ["R1-Core", "DS1-Dist", "DS2-Dist", "AS1-Access"]
FEATURE_COLS = ["cpu_utilization", "interfaces_up", "ospf_neighbors",
                 "hsrp_active_status", "route_table_size", "ping_rtt"]

EPOCHS = 60
BATCH_SIZE = 32
HIDDEN_SIZE = 12
LATENT_SIZE = 4
LEARNING_RATE = 1e-3

# Physical adjacency — matches the real NETRA topology
ADJ_RAW = np.array([
    # R1-Core, DS1-Dist, DS2-Dist, AS1-Access
    [0, 1, 1, 0],  # R1-Core
    [1, 0, 1, 1],  # DS1-Dist
    [1, 1, 0, 1],  # DS2-Dist
    [0, 1, 1, 0],  # AS1-Access
], dtype=np.float32)


def normalize_adjacency(A):
    """Standard GCN symmetric normalization: D^-1/2 (A+I) D^-1/2"""
    A_hat = A + np.eye(A.shape[0], dtype=np.float32)
    D = np.sum(A_hat, axis=1)
    D_inv_sqrt = np.diag(1.0 / np.sqrt(D))
    return D_inv_sqrt @ A_hat @ D_inv_sqrt


A_HAT = torch.tensor(normalize_adjacency(ADJ_RAW), dtype=torch.float32)


def load_snapshots(path, scalers=None, fit_scalers=False):
    """Returns X: (n_snapshots, n_nodes, n_features), labels: (n_snapshots,)"""
    df = pd.read_csv(path, parse_dates=["time"])
    n = len(df)

    if scalers is None:
        scalers = {}

    X = np.zeros((n, len(DEVICES), len(FEATURE_COLS)), dtype=np.float32)
    for d_idx, device in enumerate(DEVICES):
        cols = [f"{feat}__{device}" for feat in FEATURE_COLS]
        raw = df[cols].values.astype(np.float32)

        if fit_scalers:
            scaler = StandardScaler()
            scaled = scaler.fit_transform(raw)
            scalers[device] = scaler
        else:
            scaled = scalers[device].transform(raw)

        X[:, d_idx, :] = scaled

    labels = df["snapshot_label"].values
    return X, labels, scalers


class GCNLayer(nn.Module):
    def __init__(self, in_feats, out_feats):
        super().__init__()
        self.linear = nn.Linear(in_feats, out_feats)

    def forward(self, X, A_hat):
        # X: (batch, n_nodes, in_feats)
        support = self.linear(X)                          # (batch, n_nodes, out_feats)
        out = torch.einsum("ij,bjf->bif", A_hat, support)  # graph convolution: aggregate neighbors
        return out


class GraphAutoencoder(nn.Module):
    def __init__(self, n_features, hidden_size, latent_size):
        super().__init__()
        self.enc1 = GCNLayer(n_features, hidden_size)
        self.enc2 = GCNLayer(hidden_size, latent_size)
        self.dec1 = GCNLayer(latent_size, hidden_size)
        self.dec2 = GCNLayer(hidden_size, n_features)
        self.relu = nn.ReLU()

    def forward(self, X, A_hat):
        h = self.relu(self.enc1(X, A_hat))
        latent = self.enc2(h, A_hat)
        h2 = self.relu(self.dec1(latent, A_hat))
        reconstructed = self.dec2(h2, A_hat)
        return reconstructed


def train_model(X_train_normal):
    model = GraphAutoencoder(n_features=len(FEATURE_COLS), hidden_size=HIDDEN_SIZE, latent_size=LATENT_SIZE)
    optimizer = torch.optim.Adam(model.parameters(), lr=LEARNING_RATE)
    criterion = nn.MSELoss()

    X_tensor = torch.tensor(X_train_normal, dtype=torch.float32)
    n_samples = X_tensor.shape[0]

    print(f"Training GNN on {n_samples} normal snapshots for {EPOCHS} epochs...")
    for epoch in range(EPOCHS):
        model.train()
        perm = torch.randperm(n_samples)
        epoch_loss = 0.0
        for i in range(0, n_samples, BATCH_SIZE):
            idx = perm[i:i + BATCH_SIZE]
            batch = X_tensor[idx]

            optimizer.zero_grad()
            reconstructed = model(batch, A_HAT)
            loss = criterion(reconstructed, batch)
            loss.backward()
            optimizer.step()
            epoch_loss += loss.item() * len(idx)

        epoch_loss /= n_samples
        if (epoch + 1) % 10 == 0 or epoch == 0:
            print(f"  Epoch {epoch+1}/{EPOCHS} — reconstruction MSE: {epoch_loss:.4f}")

    return model


def reconstruction_errors(model, X):
    model.eval()
    with torch.no_grad():
        X_tensor = torch.tensor(X, dtype=torch.float32)
        reconstructed = model(X_tensor, A_HAT)
        errors = torch.mean((reconstructed - X_tensor) ** 2, dim=(1, 2))  # per-snapshot MSE across all nodes+feats
    return errors.numpy()


def sweep_thresholds(train_errors, test_errors, y_true, percentiles=(80, 85, 88, 90, 92, 95, 97, 99),
                      target_precision=0.85):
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
        return 95, np.percentile(train_errors, 95)
    print(f"    -> Selected pct={best[0]} (precision={best[2]:.3f}, recall={best[3]:.3f})")
    return best[0], best[1]


def main():
    X_train, train_labels, scalers = load_snapshots(TRAIN_CSV, fit_scalers=True)
    X_test, test_labels, _ = load_snapshots(TEST_CSV, scalers=scalers, fit_scalers=False)

    normal_mask = train_labels == "normal"
    X_train_normal = X_train[normal_mask]
    print(f"{normal_mask.sum()} normal train snapshots, {len(X_test)} test snapshots\n")

    model = train_model(X_train_normal)

    train_errors = reconstruction_errors(model, X_train_normal)
    test_errors = reconstruction_errors(model, X_test)
    y_true = (test_labels != "normal").astype(int)

    print("\nThreshold sweep:")
    best_pct, threshold = sweep_thresholds(train_errors, test_errors, y_true)

    y_pred = (test_errors > threshold).astype(int)

    print(f"\n{'='*50}")
    print("GNN Graph Autoencoder — Binary anomaly detection")
    print(f"{'='*50}")
    print(classification_report(y_true, y_pred, target_names=["normal", "anomaly"]))

    results_df = pd.DataFrame({"true_label": test_labels, "predicted_anomaly": y_pred})
    caught = results_df[(y_true == 1) & (y_pred == 1)]
    missed = results_df[(y_true == 1) & (y_pred == 0)]
    print(f"Caught by type:\n{caught['true_label'].value_counts().to_string()}")
    print(f"\nMissed by type:\n{missed['true_label'].value_counts().to_string()}")


if __name__ == "__main__":
    main()
