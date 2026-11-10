import os
import time
from datetime import datetime
import paramiko
from netmiko import ConnectHandler, NetmikoTimeoutException, NetmikoAuthenticationException
from dotenv import load_dotenv
import collector

load_dotenv()

# Jump host (CML controller) credentials — stored in .env
JUMP_HOST = os.getenv("JUMP_HOST", "192.168.133.128")
JUMP_PORT = int(os.getenv("JUMP_PORT", 1122))
JUMP_USER = os.getenv("JUMP_USER", "sysadmin")
JUMP_PASSWORD = os.getenv("JUMP_PASSWORD")

# Management-network IPs (reachable only via the jump host)
DEVICES = {
    "R1-Core": {
        "device_type": "cisco_ios",
        "host": "192.168.255.151",
        "username": "admin",
        "password": "password",
        "secret": "password",
    },
    "DS1-Dist": {
        "device_type": "cisco_ios",
        "host": "192.168.255.37",
        "username": "admin",
        "password": "password",
        "secret": "password",
    },
    "DS2-Dist": {
        "device_type": "cisco_ios",
        "host": "192.168.255.106",
        "username": "admin",
        "password": "password",
        "secret": "password",
    },
    "AS1-Access": {
        "device_type": "cisco_ios",
        "host": "192.168.255.238",
        "username": "admin",
        "password": "password",
        "secret": "password",
    },
}

BASE_COMMANDS = [
    "show processes cpu sorted",
    "show ip interface brief",
    "show ip ospf neighbor",
    "show standby brief",
    "show ip route summary",
]

# Only devices with real IP routing get a ping test.
# AS1-Access is pure L2 — no route to 10.0.1.1, would hang/timeout the whole session.
# R1-Core pinging itself doesn't make sense, so it's skipped too.
PING_TARGETS = {
    "R1-Core": None,
    "DS1-Dist": "10.0.1.1",
    "DS2-Dist": "10.0.1.1",
    "AS1-Access": None,
}


def poll_network():
    """Opens one jump-host connection, tunnels to each device through it, harvests data."""
    jump_client = paramiko.SSHClient()
    jump_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    try:
        jump_client.connect(JUMP_HOST, port=JUMP_PORT, username=JUMP_USER, password=JUMP_PASSWORD)
    except Exception as e:
        print(f"[-] Could not connect to jump host {JUMP_HOST}: {e}")
        return

    transport = jump_client.get_transport()

    for device_name, device_config in DEVICES.items():
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] Polling {device_name}...")
        raw_responses = {}

        commands = BASE_COMMANDS.copy()
        ping_target = PING_TARGETS.get(device_name)
        if ping_target:
            commands.append(f"ping {ping_target}")

        try:
            channel = transport.open_channel(
                "direct-tcpip",
                (device_config["host"], 22),
                ("127.0.0.1", 0),
            )

            conn_params = dict(device_config)
            conn_params["sock"] = channel

            with ConnectHandler(**conn_params) as net_connect:
                net_connect.enable()
                for cmd in commands:
                    output = net_connect.send_command(cmd, read_timeout=15)
                    if "Invalid input" not in output:
                        raw_responses[cmd] = output

            if raw_responses:
                collector.process_and_store(device_name, raw_responses)

        except (NetmikoTimeoutException, NetmikoAuthenticationException) as e:
            print(f"[-] Connection Error for {device_name}: {e}")
        except Exception as e:
            print(f"[-] Unexpected Error for {device_name}: {e}")

    jump_client.close()


if __name__ == "__main__":
    print("Starting Comprehensive SSH Polling Loop (30s intervals). Press Ctrl+C to stop.")

    while True:
        start_time = time.time()

        poll_network()

        execution_time = time.time() - start_time
        sleep_duration = max(0.1, 15.0 - execution_time)

        print(f"Sleeping for {round(sleep_duration, 2)} seconds...")
        time.sleep(sleep_duration)
