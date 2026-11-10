import pandas as pd

INPUT_CSV = "cleaned_dataset.csv"
OUTPUT_CSV = "aligned_snapshots.csv"

BUCKET_SECONDS = 15
DEVICES = ["R1-Core", "DS1-Dist", "DS2-Dist", "AS1-Access"]
FEATURE_COLS = ["cpu_utilization", "interfaces_up", "ospf_neighbors",
                 "hsrp_active_status", "route_table_size", "ping_rtt"]


def main():
    df = pd.read_csv(INPUT_CSV, parse_dates=["time"])
    print(f"Loaded {len(df)} rows.")

    # Round each timestamp down to its bucket
    df["bucket"] = df["time"].dt.floor(f"{BUCKET_SECONDS}s")

    # For rows sharing a (bucket, device), keep the most recent one
    df = df.sort_values("time").drop_duplicates(subset=["bucket", "device"], keep="last")

    # Pivot: one row per bucket, columns = device_feature combos
    wide = df.pivot(index="bucket", columns="device", values=FEATURE_COLS + ["label"])
    wide.columns = [f"{feat}__{dev}" for feat, dev in wide.columns]
    wide = wide.reset_index().rename(columns={"bucket": "time"})

    # A bucket is only usable if ALL 4 devices reported in it — drop incomplete snapshots
    before = len(wide)
    device_cols_present = [c for c in wide.columns if c.startswith("label__")]
    wide = wide.dropna(subset=device_cols_present)
    after = len(wide)
    print(f"Dropped {before - after} incomplete snapshots (missing one or more devices), kept {after}.")

    # Snapshot-level label: anomalous if ANY device shows a non-normal label in that bucket
    label_cols = [c for c in wide.columns if c.startswith("label__")]

    def snapshot_label(row):
        labels = set(row[label_cols].values) - {"normal"}
        return list(labels)[0] if labels else "normal"

    wide["snapshot_label"] = wide.apply(snapshot_label, axis=1)
    wide = wide.drop(columns=label_cols)

    print("\nSnapshot label distribution:")
    print(wide["snapshot_label"].value_counts())

    wide.to_csv(OUTPUT_CSV, index=False)
    print(f"\nSaved aligned snapshots to {OUTPUT_CSV} ({len(wide)} rows, {len(wide.columns)} columns)")


if __name__ == "__main__":
    main()
