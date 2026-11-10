import os
import json
import pandas as pd
from datetime import timedelta
from influxdb_client import InfluxDBClient
from dotenv import load_dotenv

load_dotenv()

INFLUX_URL = "http://localhost:8086"
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN")
INFLUX_ORG = os.getenv("INFLUX_ORG")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET")

ANOMALY_LOG = "anomaly_log.jsonl"
OUTPUT_CSV = "labeled_dataset.csv"
BUFFER_SECONDS = 15


def fetch_telemetry():
    query = f'''
    from(bucket: "{INFLUX_BUCKET}")
      |> range(start: -30d)
      |> filter(fn: (r) => r._measurement == "network_node_telemetry")
      |> pivot(rowKey:["_time"], columnKey: ["_field"], valueColumn: "_value")
    '''
    with InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG) as client:
        df = client.query_api().query_data_frame(query, org=INFLUX_ORG)

    if isinstance(df, list):
        df = pd.concat(df, ignore_index=True)

    keep_cols = ["_time", "device", "cpu_utilization", "interfaces_up",
                 "ospf_neighbors", "hsrp_active_status", "route_table_size", "ping_rtt"]
    df = df[[c for c in keep_cols if c in df.columns]]
    df = df.rename(columns={"_time": "time"})
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df = df[df["time"] >= pd.Timestamp("2026-07-07", tz="UTC")]
    return df


def load_anomaly_windows():
    """Each window now also carries WHICH device(s) are actually affected."""
    windows = []
    with open(ANOMALY_LOG, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            start = pd.to_datetime(entry["start_time"], utc=True) - timedelta(seconds=BUFFER_SECONDS)
            end = pd.to_datetime(entry["end_time"], utc=True) + timedelta(seconds=BUFFER_SECONDS)

            # Figure out which devices are genuinely involved
            affected = set()
            target = entry.get("target", "")
            details = entry.get("details", {})

            if ":" in target:
                # e.g. "R1-Core:GigabitEthernet0/1" — link_shutdown / ospf_flap
                affected.add(target.split(":")[0])
                if "peer" in details:
                    affected.add(details["peer"])
            elif "_to_" in target:
                # e.g. "R1-Core_to_DS1-Dist" — link_condition
                parts = target.split("_to_")
                affected.update(parts)

            windows.append((start, end, entry["anomaly_type"], affected))
    return windows


def label_row(timestamp, device, windows):
    for start, end, anomaly_type, affected_devices in windows:
        if start <= timestamp <= end and device in affected_devices:
            return anomaly_type
    return "normal"


def main():
    print("Fetching telemetry from InfluxDB...")
    df = fetch_telemetry()
    print(f"Pulled {len(df)} raw telemetry rows across {df['device'].nunique()} devices.")

    print("Loading anomaly windows...")
    windows = load_anomaly_windows()
    print(f"Loaded {len(windows)} anomaly events.")

    print("Labeling rows (target-aware — only affected devices get labeled)...")
    df["label"] = df.apply(lambda row: label_row(row["time"], row["device"], windows), axis=1)

    print("\nLabel distribution (overall):")
    print(df["label"].value_counts())

    print("\nLabel distribution by device:")
    print(df.groupby("device")["label"].value_counts())

    df = df.sort_values(["device", "time"]).reset_index(drop=True)
    df.to_csv(OUTPUT_CSV, index=False)
    print(f"\nSaved labeled dataset to {OUTPUT_CSV} ({len(df)} rows, {len(df.columns)} columns)")


if __name__ == "__main__":
    main()
