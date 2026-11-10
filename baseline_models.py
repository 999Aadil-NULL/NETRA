import pandas as pd
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import classification_report

TRAIN_CSV = "lstm_train.csv"
TEST_CSV = "lstm_test.csv"

FEATURE_COLS = ["cpu_utilization", "interfaces_up", "ospf_neighbors",
                 "hsrp_active_status", "route_table_size", "ping_rtt"]


def load_data():
    train = pd.read_csv(TRAIN_CSV, parse_dates=["time"])
    test = pd.read_csv(TEST_CSV, parse_dates=["time"])
    return train, test


def zscore_baseline(train, test, threshold=2.0):
    """Flags a row as anomalous if any feature is more than `threshold` std devs from the
    per-device training mean. Simple, interpretable, no training beyond mean/std."""
    results = []
    for device in train["device"].unique():
        train_dev = train[train["device"] == device]
        test_dev = test[test["device"] == device].copy()

        means = train_dev[FEATURE_COLS].mean()
        stds = train_dev[FEATURE_COLS].std().replace(0, 1e-9)  # avoid div-by-zero for constant features

        z_scores = (test_dev[FEATURE_COLS] - means) / stds
        test_dev["predicted_anomaly"] = (z_scores.abs() > threshold).any(axis=1).astype(int)
        results.append(test_dev)

    return pd.concat(results, ignore_index=True)


def isolation_forest_baseline(train, test, contamination=0.35):
    """Trains one Isolation Forest per device (since normal ranges differ a lot by device role,
    e.g. AS1-Access vs R1-Core)."""
    results = []
    for device in train["device"].unique():
        train_dev = train[train["device"] == device]
        test_dev = test[test["device"] == device].copy()

        scaler = StandardScaler()
        X_train = scaler.fit_transform(train_dev[FEATURE_COLS])
        X_test = scaler.transform(test_dev[FEATURE_COLS])

        model = IsolationForest(contamination=contamination, random_state=42)
        model.fit(X_train)

        preds = model.predict(X_test)  # -1 = anomaly, 1 = normal
        test_dev["predicted_anomaly"] = (preds == -1).astype(int)
        results.append(test_dev)

    return pd.concat(results, ignore_index=True)


def evaluate(df, model_name):
    y_true = (df["label"] != "normal").astype(int)
    y_pred = df["predicted_anomaly"]

    print(f"\n{'='*50}")
    print(f"{model_name} — Binary anomaly detection (any anomaly type vs normal)")
    print(f"{'='*50}")
    print(classification_report(y_true, y_pred, target_names=["normal", "anomaly"]))

    # Also break down: of the anomalies caught, which types were they?
    caught = df[(y_true == 1) & (y_pred == 1)]
    missed = df[(y_true == 1) & (y_pred == 0)]
    print(f"Caught by type:\n{caught['label'].value_counts().to_string()}")
    print(f"\nMissed by type:\n{missed['label'].value_counts().to_string()}")


def main():
    train, test = load_data()
    print(f"Train: {len(train)} rows | Test: {len(test)} rows\n")

    z_results = zscore_baseline(train, test)
    evaluate(z_results, "Z-Score Baseline")

    if_results = isolation_forest_baseline(train, test)
    evaluate(if_results, "Isolation Forest Baseline")


if __name__ == "__main__":
    main()
