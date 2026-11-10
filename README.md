# NETRA

**Network Telemetry & Reconnaissance for Anomaly detection**

An end-to-end network anomaly detection system built on a live Cisco Modeling Labs
topology. NETRA collects device telemetry, injects controlled faults to generate
labeled data, and compares a temporal model (LSTM autoencoder) with a topology-aware
model (graph convolutional autoencoder).

**Key finding:** the graph model outperforms the per-device temporal model, with the
largest gain on link failures (recall 45% → 81%). A link failure is visible on both
endpoints at once, and graph convolution lets each device use its neighbors' state as
corroborating evidence.

## Topology

```
              R1-Core (OSPF)
              /          \
       DS1-Dist ------- DS2-Dist      HSRP VIP 192.168.10.1
              \          /            (DS1 active, DS2 standby)
              AS1-Access (L2)
                   |
                 Host-1
```

A separate out-of-band management network (`192.168.255.0/24`) is used for all
polling and fault injection, so monitoring traffic never touches the production path.

## Pipeline

| Stage | Script | Output |
|---|---|---|
| Telemetry collection | `ssh_polling.py`, `collector.py` | 6 metrics per device every 15s → InfluxDB |
| Fault injection | `chaos.py` | `anomaly_log.jsonl` (ground-truth labels) |
| Labeling | `label_dataset.py` | `labeled_dataset.csv` |
| Cleaning | `clean_dataset.py` | `cleaned_dataset.csv` |
| Graph snapshots | `align_snapshots.py` | `aligned_snapshots.csv` |
| Train/test split | `split_dataset.py` | `lstm_*.csv`, `gnn_*.csv` |
| Models | `baseline_models.py`, `lstm_autoencoder.py`, `gnn_model.py` | Evaluation reports |

**Features:** CPU utilization, interfaces up, OSPF neighbors, HSRP active status,
routing table size, ping RTT.

**Fault classes:**
- `link_shutdown`: sustained interface outage
- `ospf_flap`: repeated up/down cycling of an OSPF link
- `link_condition`: latency, loss and bandwidth degradation with no outage

## Results

All models are trained on normal data only and flag anomalies by deviation from it.
Evaluated on a chronologically held-out test set.

| Model | Precision | Recall | F1 |
|---|---|---|---|
| Z-score | 0.31 | — | 0.31 |
| Isolation Forest | 0.76 | 0.32 | 0.45 |
| LSTM autoencoder | 0.91 | 0.41 | 0.57 |
| **GNN autoencoder** | **0.94** | **0.55** | **0.70** |

| Fault class | LSTM recall | GNN recall |
|---|---|---|
| link_shutdown | 45% | 81% |
| ospf_flap | 59% | 62% |
| link_condition | 14% | 21% |

## Quick start

The processed datasets are included, so the models run without a CML lab:

```bash
git clone https://github.com/999Aadil-NULL/NETRA.git
cd NETRA
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt

python baseline_models.py
python lstm_autoencoder.py
python gnn_model.py
```

## Full pipeline (requires CML)

```bash
cp .env.example .env          # fill in jump host, InfluxDB and CML credentials
docker compose up -d          # InfluxDB (:8086) and Grafana (:3000)

python ssh_polling.py         # telemetry collection
python chaos.py               # fault injection, in a second terminal

python label_dataset.py && python clean_dataset.py \
  && python align_snapshots.py && python split_dataset.py
```

## Limitations

- `link_condition` is the hardest class for every model, since it only shows as a
  sustained latency plateau.
- AS1-Access is a pure Layer 2 switch with few varying features, so its recall stays low.
- The GNN uses single snapshots and has no temporal component.
- Faults make up about half the test data, far above real-world rates.
- Lab credentials are not suitable for production.

## Future work

- Spatio-temporal GNN combining graph convolution with sequence modeling
- Richer telemetry: packet loss, interface error counters, IP SLA, syslog
- Larger topologies and multi-seed evaluation for confidence intervals

## Tech stack

Cisco Modeling Labs · Python · Netmiko / Paramiko · InfluxDB · Grafana · pandas ·
scikit-learn · PyTorch