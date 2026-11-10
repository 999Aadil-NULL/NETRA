import os
import json
import time
import random
from datetime import datetime, timezone
import paramiko
from netmiko import ConnectHandler
from dotenv import load_dotenv
from virl2_client import ClientLibrary

load_dotenv()

JUMP_HOST = os.getenv("JUMP_HOST", "192.168.133.128")
JUMP_PORT = int(os.getenv("JUMP_PORT", 1122))
JUMP_USER = os.getenv("JUMP_USER", "sysadmin")
JUMP_PASSWORD = os.getenv("JUMP_PASSWORD")

CML_WEB_URL = os.getenv("CML_WEB_URL", f"https://{JUMP_HOST}")
CML_WEB_USER = os.getenv("CML_WEB_USER", "admin")
CML_WEB_PASSWORD = os.getenv("CML_WEB_PASSWORD")
CML_LAB_ID = os.getenv("CML_LAB_ID")

DEVICES = {
    "R1-Core": {"device_type": "cisco_ios", "host": "192.168.255.151", "username": "admin", "password": "password", "secret": "password"},
    "DS1-Dist": {"device_type": "cisco_ios", "host": "192.168.255.37", "username": "admin", "password": "password", "secret": "password"},
    "DS2-Dist": {"device_type": "cisco_ios", "host": "192.168.255.106", "username": "admin", "password": "password", "secret": "password"},
    "AS1-Access": {"device_type": "cisco_ios", "host": "192.168.255.238", "username": "admin", "password": "password", "secret": "password"},
}

# OSPF-carrying links — used for ospf_flap (needs real OSPF adjacency to oscillate)
OSPF_LINKS = [
    {"device": "R1-Core", "interface": "GigabitEthernet0/1", "peer": "DS1-Dist"},
    {"device": "R1-Core", "interface": "GigabitEthernet0/2", "peer": "DS2-Dist"},
]

# All links (OSPF + trunk) — used for link_shutdown, since trunk failures are a genuinely
# different fault class (STP reconvergence, HSRP redundancy stress) vs OSPF link loss
SHUTDOWN_TARGETS = OSPF_LINKS + [
    {"device": "DS1-Dist", "interface": "GigabitEthernet0/1", "peer": "DS2-Dist"},   # cross-link trunk
    {"device": "DS1-Dist", "interface": "GigabitEthernet0/2", "peer": "AS1-Access"}, # access trunk
    {"device": "DS2-Dist", "interface": "GigabitEthernet0/2", "peer": "AS1-Access"}, # access trunk
]

CONDITIONABLE_LINKS = {
    "R1-Core_to_DS1-Dist": "298835bf-8ffb-4fcf-b7bd-834f0451dc3f",
    "R1-Core_to_DS2-Dist": "1d400e0b-d786-493e-b61e-3e5a0720feec",
}

CONDITION_PRESETS = ["3g", "dialup", "dsl1", "satellite", "wan1"]

LOG_FILE = "anomaly_log.jsonl"


def log_event(anomaly_type, target, start_time, end_time, details=None):
    entry = {
        "anomaly_type": anomaly_type,
        "target": target,
        "start_time": start_time,
        "end_time": end_time,
        "details": details or {},
    }
    with open(LOG_FILE, "a") as f:
        f.write(json.dumps(entry) + "\n")
    print(f"[CHAOS] Logged event: {entry}")


def get_tunneled_connection(jump_client, device_config):
    transport = jump_client.get_transport()
    channel = transport.open_channel(
        "direct-tcpip",
        (device_config["host"], 22),
        ("127.0.0.1", 0),
    )
    conn_params = dict(device_config)
    conn_params["sock"] = channel
    return ConnectHandler(**conn_params)


def open_jump():
    jump_client = paramiko.SSHClient()
    jump_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    jump_client.connect(JUMP_HOST, port=JUMP_PORT, username=JUMP_USER, password=JUMP_PASSWORD)
    return jump_client


def link_shutdown():
    """Sustained outage on a random link (OSPF or trunk) — duration randomized each time."""
    link = random.choice(SHUTDOWN_TARGETS)
    duration = random.randint(30, 180)
    device_name, interface, peer = link["device"], link["interface"], link["peer"]
    start_time = datetime.now(timezone.utc).isoformat()

    jump_client = open_jump()
    try:
        print(f"[CHAOS] link_shutdown: {device_name} {interface} (peer: {peer}) DOWN for {duration}s")
        with get_tunneled_connection(jump_client, DEVICES[device_name]) as conn:
            conn.enable()
            conn.send_config_set([f"interface {interface}", "shutdown"])
        time.sleep(duration)
        with get_tunneled_connection(jump_client, DEVICES[device_name]) as conn:
            conn.enable()
            conn.send_config_set([f"interface {interface}", "no shutdown"])
        print(f"[CHAOS] link_shutdown: {device_name} {interface} restored")
    finally:
        jump_client.close()

    end_time = datetime.now(timezone.utc).isoformat()
    log_event("link_shutdown", f"{device_name}:{interface}", start_time, end_time, {"peer": peer, "duration_s": duration})


def ospf_flap():
    """Rapidly cycles an OSPF link up/down — cycle count and timing randomized each time."""
    link = random.choice(OSPF_LINKS)
    cycles = random.randint(2, 6)
    up_time = random.randint(5, 12)
    down_time = random.randint(4, 10)
    device_name, interface, peer = link["device"], link["interface"], link["peer"]
    start_time = datetime.now(timezone.utc).isoformat()

    jump_client = open_jump()
    try:
        print(f"[CHAOS] ospf_flap: {device_name} {interface} (peer: {peer}) — {cycles} cycles")
        for i in range(cycles):
            with get_tunneled_connection(jump_client, DEVICES[device_name]) as conn:
                conn.enable()
                conn.send_config_set([f"interface {interface}", "shutdown"])
            time.sleep(down_time)
            with get_tunneled_connection(jump_client, DEVICES[device_name]) as conn:
                conn.enable()
                conn.send_config_set([f"interface {interface}", "no shutdown"])
            time.sleep(up_time)
        print(f"[CHAOS] ospf_flap: complete")
    finally:
        jump_client.close()

    end_time = datetime.now(timezone.utc).isoformat()
    log_event("ospf_flap", f"{device_name}:{interface}", start_time, end_time,
              {"peer": peer, "cycles": cycles, "up_time_s": up_time, "down_time_s": down_time})


def link_condition():
    """Degrades a link using a randomly chosen preset — duration randomized each time."""
    link_key = random.choice(list(CONDITIONABLE_LINKS.keys()))
    link_id = CONDITIONABLE_LINKS[link_key]
    preset = random.choice(CONDITION_PRESETS)
    duration = random.randint(60, 240)
    start_time = datetime.now(timezone.utc).isoformat()

    cl = ClientLibrary(CML_WEB_URL, CML_WEB_USER, CML_WEB_PASSWORD, ssl_verify=False)
    lab = cl.join_existing_lab(CML_LAB_ID)

    target_link = None
    for l in lab.links():
        if l.id == link_id:
            target_link = l
            break

    if target_link is None:
        print(f"[CHAOS] link_condition: link ID {link_id} not found in lab, skipping")
        return

    print(f"[CHAOS] link_condition: {link_key} set to '{preset}' profile for {duration}s")
    target_link.set_condition_by_name(preset)
    time.sleep(duration)
    target_link.set_condition(enabled=False)
    print(f"[CHAOS] link_condition: {link_key} restored to normal")

    end_time = datetime.now(timezone.utc).isoformat()
    log_event("link_condition", link_key, start_time, end_time, {"preset": preset, "duration_s": duration})


ANOMALY_FUNCS = [link_shutdown, ospf_flap, link_condition]

# Average 10 minutes between events (exponential/Poisson process — models random real-world
# fault occurrence, avoids the fixed-rhythm pattern a model could learn to exploit), clamped
# to a sane range so it never fires instantly or waits absurdly long.
MEAN_WAIT_SECONDS = 300
MIN_WAIT_SECONDS = 90
MAX_WAIT_SECONDS = 1800


if __name__ == "__main__":
    print("Chaos Machine Initialized.")
    while True:
        sleep_time = min(max(random.expovariate(1 / MEAN_WAIT_SECONDS), MIN_WAIT_SECONDS), MAX_WAIT_SECONDS)
        print(f"[CHAOS] Sleeping {round(sleep_time)}s before next strike.")
        time.sleep(sleep_time)
        anomaly_fn = random.choice(ANOMALY_FUNCS)
        try:
            anomaly_fn()
        except Exception as e:
            print(f"[CHAOS] Anomaly injection failed: {e}")
