import pandas as pd

INPUT_CSV = "labeled_dataset.csv"
OUTPUT_CSV = "cleaned_dataset.csv"

PING_SENTINEL_MS = 999  # represents "no response" — a failed ping, not a missing value


def main():
    df = pd.read_csv(INPUT_CSV, parse_dates=["time"])
    print(f"Loaded {len(df)} rows.")

    df = df.sort_values(["device", "time"]).reset_index(drop=True)

    # ping_rtt: NaN usually means the ping genuinely failed (e.g. during link_shutdown) —
    # fill with a high sentinel value rather than 0, since 0 would misleadingly look like a great connection
    df["ping_rtt"] = df["ping_rtt"].fillna(PING_SENTINEL_MS)

    # All other numeric fields: forward-fill per device (a single missed poll is usually a transient blip)
    numeric_cols = ["cpu_utilization", "interfaces_up", "ospf_neighbors",
                     "hsrp_active_status", "route_table_size"]
    for col in numeric_cols:
        df[col] = df.groupby("device")[col].ffill()

    # Any remaining NaNs (e.g. at the very start of a device's series, nothing to forward-fill from)
    # get backfilled as a last resort
    for col in numeric_cols + ["ping_rtt"]:
        df[col] = df.groupby("device")[col].bfill()

    remaining_nans = df[numeric_cols + ["ping_rtt"]].isna().sum()
    print("\nRemaining NaNs per column after cleaning:")
    print(remaining_nans)

    print("\nLabel distribution after cleaning:")
    print(df["label"].value_counts())

    df.to_csv(OUTPUT_CSV, index=False)
    print(f"\nSaved cleaned dataset to {OUTPUT_CSV} ({len(df)} rows)")


if __name__ == "__main__":
    main()
