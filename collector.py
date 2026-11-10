# Importing necessary libraries 
import os
import re
import json 
from ntc_templates.parse import parse_output
from main_output import output
from datetime import datetime, timezone
from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS
from dotenv import load_dotenv

load_dotenv()

INFLUX_URL = "http://localhost:8086"
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN")
INFLUX_ORG = os.getenv("INFLUX_ORG")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET")


def parse_cpu(raw_text):
    match = re.search(re.escape("five seconds:") + r"\s+(\d+)%", raw_text)
    return int(match.group(1)) if match else None

def parse_ping(raw_text):
    match = re.search(r"min/avg/max\s*=\s*\d+/(\d+)/\d+\s*ms", raw_text)
    return int(match.group(1)) if match else None


def process_and_store(device_name, raw_data):
    """Accepts raw text data block, parses all 6 required metrics, and writes to InfluxDB."""
    metrics = {}

    # 1. CPU Load
    cpu_text = raw_data.get("show processes cpu sorted", "")
    metrics["cpu_utilization_pct"] = parse_cpu(cpu_text)

    # 2. Interface Status (Up Count)
    int_text = raw_data.get("show ip interface brief", "")
    try:
        parsed_ints = parse_output(platform="cisco_ios", command="show ip interface brief", data=int_text)
        metrics["interfaces_up_count"] = sum(1 for i in parsed_ints if i['status'] == 'up' and i['proto'] == 'up')
    except Exception:
        metrics["interfaces_up_count"] = None

    # 3. OSPF Neighbor Count
    ospf_text = raw_data.get("show ip ospf neighbor", "")
    try:
        parsed_ospf = parse_output(platform="cisco_ios", command="show ip ospf neighbor", data=ospf_text)
        metrics["ospf_neighbor_count"] = len(parsed_ospf)
    except Exception:
        metrics["ospf_neighbor_count"] = None

    # 4. HSRP State
    hsrp_text = raw_data.get("show standby brief", "")
    try:
        parsed_hsrp = parse_output(platform="cisco_ios", command="show standby brief", data=hsrp_text)
        state_str = parsed_hsrp[0].get("state") if parsed_hsrp else "Unknown"
        metrics["hsrp_active_status"] = 1 if state_str == "Active" else 0
    except Exception:
        metrics["hsrp_active_status"] = 0

    # 5. Route Table Size (Total Networks) — read the "Total" row's "networks" field
    route_text = raw_data.get("show ip route summary", "")
    try:
        parsed_routes = parse_output(platform="cisco_ios", command="show ip route summary", data=route_text)
        total_row = next((r for r in parsed_routes if r.get("route_source") == "Total"), None)
        metrics["route_table_size"] = int(total_row["networks"]) if total_row else 0
    except Exception as e:
        print(f"Route parsing exception for {device_name}: {e}")
        metrics["route_table_size"] = None

    # 6. Ping RTT
    ping_key = next((k for k in raw_data.keys() if k.startswith("ping")), None)
    if ping_key:
        metrics["ping_rtt_ms"] = parse_ping(raw_data[ping_key])

    print(f"[{datetime.now().strftime('%H:%M:%S')}] Parsed All 6 Metrics for {device_name}: {json.dumps(metrics)}")

    point = Point("network_node_telemetry") \
        .tag("device", device_name) \
        .time(datetime.utcnow(), WritePrecision.NS)

    field_map = {
        "cpu_utilization": metrics.get("cpu_utilization_pct"),
        "interfaces_up": metrics.get("interfaces_up_count"),
        "ospf_neighbors": metrics.get("ospf_neighbor_count"),
        "hsrp_active_status": metrics.get("hsrp_active_status"),
        "route_table_size": metrics.get("route_table_size"),
        "ping_rtt": metrics.get("ping_rtt_ms"),
    }

    for field_name, value in field_map.items():
        if value is not None:
            point = point.field(field_name, value)

    with InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG) as client:
        write_api = client.write_api(write_options=SYNCHRONOUS)
        try:
            write_api.write(bucket=INFLUX_BUCKET, org=INFLUX_ORG, record=point)
            print(f" Successfully stored telemetry for {device_name} ({len(field_map)} fields attempted).")
        except Exception as e:
            print(f" Database Write Failed: {e}")


if __name__ == "__main__":
    print("--- Initiating Toy Data Test ---")
    process_and_store("R1-Core", output)
