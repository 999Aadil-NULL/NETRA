import json
import pandas as pd

CLEANED_CSV = "cleaned_dataset.csv"
ALIGNED_CSV = "aligned_snapshots.csv"
ANOMALY_LOG = "anomaly_log.jsonl"

TEST_FRACTION = 0.2
BUFFER_SECONDS = 15


def load_event_windows():
    windows = []
    with open(ANOMALY_LOG, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            start = pd.to_datetime(entry["start_time"], utc=True) - pd.Timedelta(seconds=BUFFER_SECONDS)
            end = pd.to_datetime(entry["end_time"], utc=True) + pd.Timedelta(seconds=BUFFER_SECONDS)
            windows.append((start, end))
    return sorted(windows)


def find_safe_split_point(all_times, windows, target_frac):
    """Find a split timestamp near the target fraction that doesn't fall inside any event window."""
    all_times = sorted(all_times)
    target_idx = int(len(all_times) * (1 - target_frac))
    candidate = all_times[target_idx]

    def in_any_window(t):
        return any(start <= t <= end for start, end in windows)

    # Nudge forward until we're not inside an anomaly window
    idx = target_idx
    while idx < len(all_times) and in_any_window(all_times[idx]):
        idx += 1
    return all_times[idx] if idx < len(all_times) else all_times[-1]


def split_and_save(df, time_col, split_point, prefix):
    train = df[df[time_col] < split_point]
    test = df[df[time_col] >= split_point]
    train.to_csv(f"{prefix}_train.csv", index=False)
    test.to_csv(f"{prefix}_test.csv", index=False)
    print(f"\n{prefix}: {len(train)} train rows, {len(test)} test rows")
    label_col = "label" if "label" in df.columns else "snapshot_label"
    print(f"  Train label distribution:\n{train[label_col].value_counts().to_string()}")
    print(f"  Test label distribution:\n{test[label_col].value_counts().to_string()}")


def main():
    windows = load_event_windows()
    print(f"Loaded {len(windows)} anomaly event windows.")

    cleaned = pd.read_csv(CLEANED_CSV, parse_dates=["time"])
    aligned = pd.read_csv(ALIGNED_CSV, parse_dates=["time"])

    # Use the aligned snapshot timestamps to find a safe, consistent split point for both datasets
    split_point = find_safe_split_point(aligned["time"].tolist(), windows, TEST_FRACTION)
    print(f"\nSplit point (safe, outside any anomaly window): {split_point}")

    split_and_save(cleaned, "time", split_point, "lstm")
    split_and_save(aligned, "time", split_point, "gnn")


if __name__ == "__main__":
    main()
