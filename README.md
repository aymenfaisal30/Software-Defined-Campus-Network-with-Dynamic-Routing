# Software-Defined-Campus-Network-with-Dynamic-Routing

**EE-347 | Group 7**

An emulated campus network managed by a central SDN controller. The controller discovers the topology using LLDP, tracks hosts, calculates paths using Dijkstra's algorithm, installs OpenFlow rules along each path, and reroutes active flows when a link fails.

Three routing policies are implemented and compared: **Hop-Count, ECMP, and Load-Aware Routing.**

---

## Team Members

| Name | Registration No. | Main Responsibility |
|:---|:---:|:---|
| Aymen Faisal | 00000575366 | Path calculation (F4), REST API and CLI viewer (F9), UDP probe tool, analysis and plots, README |
| Minahil Fatima | 00000541544 | Discovery (F2), host tracking and ARP (F3), load-aware policy (F6), controller integration, T1 and T2 |
| Wajid Ali Khan | 00000546748 | Topology (F1), flow installer (F5), failure recovery and restoration (F7, F8), experiment harness, T3 |

---

## Project Overview

The system performs the following operations:

1. **Topology Discovery:** Automatically discovers switches and inter-switch links using LLDP probes.
2. **Host Tracking:** Learns connected hosts and handles ARP requests at the controller.
3. **Path Calculation:** Uses Dijkstra's algorithm to calculate paths for new flows.
4. **Flow Installation:** Installs forward and reverse OpenFlow rules on every switch along the selected path.
5. **Failure Recovery:** Detects link failures, installs new rules for affected flows, and removes outdated rules.
6. **Network Monitoring:** Displays link status, active paths, network events, and OpenFlow counters through a REST API and CLI viewer.

---

## Network Architecture

| Component | Configuration |
|:---|:---|
| Switches | 6 (s1, s2, s3, s4, s5, s6) |
| Core Switches | s1, s2 |
| Distribution Switches | s3, s4 |
| Access Switches | s5, s6 |
| Inter-Switch Links | 9 |
| Hosts | 6 (4 clients, 2 servers) |
| Core Link Speeds | 10 Mbps |
| Distribution-to-Core Link Speeds | 10 Mbps |
| Access-to-Distribution Link Speeds | 20 Mbps |
| Host Link Speeds | 100 Mbps |
| Network Emulation | Mininet and Open vSwitch |
| Operating System | Ubuntu |
| Controller Framework | OS-Ken (Ryu-compatible) |

---

## Routing Policies

Three routing policies are implemented to evaluate network performance under different traffic conditions.

| Policy | Link Cost | Tie-Breaking Method |
|:---|:---|:---|
| `hop` | 1 per link | Lowest switch name |
| `ecmp` | 1 per link | Hash of the flow 5-tuple selects among equal-cost paths |
| `load` | 1 + 9 × smoothed utilization | Uses the same path-selection function with different link weights |

**Additional Routing Details:**

- Access switches (s5 and s6) can only appear as the first or last switch in a path.
- Link utilization is calculated using port statistics collected every 2 seconds.
- An Exponentially Weighted Moving Average (EWMA) is used to smooth utilization values.
- The EWMA smoothing factor (alpha) is set to 0.5.

---

## Repository Structure

```text
Software-Defined-Campus-Network-with-Dynamic-Routing/
│
├── controller/
│   ├── routing.py
│   ├── discovery.py
│   ├── discovery_f2.py
│   ├── policy_load.py
│   ├── flows.py
│   └── campus_controller.py
│
├── topology/
│   └── campus_topo.py
│
├── api/
│   ├── rest_api.py
│   └── cli_viewer.py
│
├── tools/
│   ├── harness.py
│   ├── t1_t2_experiments.py
│   ├── t1_verified.py
│   ├── t3_failure_recovery.py
│   ├── t3_probe.py
│   ├── udp_sender.py
│   └── udp_receiver.py
│
├── analysis/
│   └── plots.py
│
├── tests/
│   └── test_routing.py
│
├── results/
│   ├── final/
│   ├── hop/
│   ├── evidence/
│   └── t1_verified/
│
├── data/
│   └── sample/
│
└── docs/
    ├── report
    └── slides
```

---

## Requirements

### General Requirements

- Python 3.10 or newer
- NetworkX
- Pytest
- Pandas
- Matplotlib
- Flask

Install the required Python packages:

```bash
pip install networkx pytest pandas matplotlib flask
```

### Additional Requirements for Full Emulation

The following tools are required on Ubuntu:

- Mininet
- Open vSwitch
- iperf3
- OS-Ken

---

## Setup Instructions

Clone the repository:

```bash
git clone https://github.com/aymenfaisal30/Software-Defined-Campus-Network-with-Dynamic-Routing.git
```

Navigate to the project directory:

```bash
cd Software-Defined-Campus-Network-with-Dynamic-Routing
```

Create a virtual environment:

```bash
python -m venv venv
```

Activate the virtual environment.

**Windows:**

```bash
venv\Scripts\activate
```

**Linux:**

```bash
source venv/bin/activate
```

Install the dependencies:

```bash
pip install networkx pytest pandas matplotlib flask
```

---

## How to Run

### 1. Running Without Mininet

The following commands can be executed on any computer without running the network emulation.

| Task | Command |
|:---|:---|
| Run unit tests for path calculation | `python -m pytest tests -v` |
| Generate graphs and tables | `python analysis/plots.py` |
| Start REST API | `python api/rest_api.py` |
| Launch CLI status viewer | `python api/cli_viewer.py --watch` |
| Start UDP receiver | `python tools/udp_receiver.py --out probe.csv` |
| Run UDP sender | `python tools/udp_sender.py --ip 127.0.0.1 --duration 5` |

The CLI viewer refreshes every second.

### 2. Running Full Emulation on Ubuntu

The following commands must be executed with root privileges using the system Python environment, not a virtual environment.

**Smoke Test:**

```bash
sudo /usr/bin/python3 tools/harness.py --smoke
```

**T1 and T2 Experiments:**

```bash
sudo /usr/bin/python3 tools/t1_t2_experiments.py --help
```

**T3 Failure Recovery:**

```bash
sudo /usr/bin/python3 tools/t3_failure_recovery.py --policy hop --reps 10
```

### Controller State

The controller writes its live state to:

```text
/tmp/sdn_state.json
```

- State updates occur every 0.5 seconds.
- The REST API reads this file to display the current network state.
- The file location can be changed using the `SDN_STATE_FILE` environment variable.
- If the file does not exist, the API serves sample data and displays the status as `sample (controller not running)`.

---

## Experimental Results

### T1: Normal Network Operation

This experiment evaluates network performance under normal operating conditions.

| Performance Metric | Result |
|:---|:---|
| TCP Transfer Size | 50 MB |
| Successful Transfers | 10 out of 10 |
| Mean Throughput | 9.55 Mbps |
| Link Utilization | 95.5% of a 10 Mbps link |
| Ping Packet Loss | 0% |
| Topology Discovery Time | 0.276 seconds |
| First-Packet RTT | 21.7 ms |
| Steady-State RTT | 12.5 ms |
| Additional First-Packet Delay | Approximately 9 ms |
| SHA-256 Checksum | Matched in a separate transfer test |

**Observation:** All 10 TCP transfers completed successfully. The average throughput reached 95.5% of the available 10 Mbps link capacity.

### T2: Load-Aware Routing Performance

This experiment compares the total throughput of load-aware routing against hop-count and ECMP under different traffic conditions.

The objective was to achieve at least a 50% throughput improvement.

| Number of Flows | Improvement vs Hop-Count | Improvement vs ECMP | +50% Objective |
|:---|---:|---:|:---:|
| 2 | -2.0% | -2.1% | Not Met |
| 4 | +69.8% | +34.0% | Met |
| 6 | +33.4% | -2.0% | Not Met |
| 4 (Simultaneous) | +98.9% | +24.0% | Met |

**Jain's Fairness Index at 4 Flows:**

| Routing Policy | Fairness Index |
|:---|---:|
| Load-Aware | 0.999 |
| ECMP | 0.838 |
| Hop-Count | 0.746 |

**Round-Trip Time (RTT):**

All three routing policies maintained an RTT between 12.4 ms and 12.8 ms.

**Observations:**

- Load-aware routing achieved significant throughput improvements with four flows.
- The highest improvement was 98.9% compared to hop-count routing with four simultaneous flows.
- Load-aware routing achieved the highest fairness index of 0.999.
- With only two flows, there was little opportunity to improve throughput.
- With six flows, ECMP and load-aware routing approached the network's throughput limit.

**Network Capacity Limitation:**

The 10 Mbps inter-switch links limit the overall network throughput.

All traffic to the servers crosses four 10 Mbps links, giving an approximate maximum network throughput of 40 Mbps.

Hop-count routing consistently uses s3, meaning traffic utilizes only two of these links. Load-aware routing can distribute traffic across alternative paths and improve overall utilization.

However, when six flows are active, ECMP and load-aware routing both approach the network's maximum capacity. This limits the possibility of achieving a further 50% improvement.

### T3: Link Failure and Recovery

This experiment evaluates the controller's ability to recover from link failures using hop-count routing over 10 repetitions.

| Performance Metric | Result |
|:---|:---|
| Routing Policy | Hop-Count |
| Number of Repetitions | 10 |
| Median Recovery Time | 192 ms |
| Mean Recovery Time | 467 ms |
| Minimum Recovery Time | 153 ms |
| Maximum Recovery Time | 2135 ms |
| Repetitions Under 1 Second | 9 out of 10 |
| Probe Packets Lost | Approximately 70 out of 3000 per repetition |
| Controller-Side Rerouting | 6 ms in a single-flow test |
| Controller-Side Rerouting in T3 Runs | 58–350 ms |

**Observations:**

- The network successfully recovered in 9 out of 10 repetitions within one second.
- Most packet losses occurred because packets were already queued behind TCP traffic on the 10 Mbps link.
- When the link failed, its queued packets were dropped.
- One repetition recorded an unusually high recovery time of 2135 ms, which remains unexplained.

---

## Known Limitations

The following limitations remain in the current implementation:

1. **T4 – Class-Based Routing:** This task was optional and was not implemented.
2. **T3 for ECMP and Load-Aware:** Experiments are still running. The available T3 results in `results/hop/` were measured using the standalone Ryu controller, whereas T1 and T2 used the integrated OS-Ken controller.
3. **LLDP Discovery Issue:** During one T3 repetition on the merged controller, every link timed out on LLDP. The discovery mechanism is still being investigated.
4. **Unexplained Recovery Time:** One T3 repetition recorded a recovery time of 2135 ms.
5. **OpenFlow Capture:** The OpenFlow capture in `results/evidence/` does not contain Flow-Mod messages. Therefore, its counts are partial and are reported separately from the controller's own counters.
6. **Controller Counters:** The controller recorded 36 Flow-Mod and 24 Flow-Removed messages.
7. **F9 Live Testing:** The CLI viewer has been tested using a file in the controller's format, but live testing on Ubuntu is still pending.

---

## Result File Formats

The analysis scripts use the following CSV files and columns.

| File | Columns |
|:---|:---|
| `throughput_runs.csv` | `policy`, `flows`, `throughput_mbps` |
| `simultaneous_runs.csv` | `policy`, `flows`, `throughput_mbps` |
| `flow_throughput.csv` | `policy`, `flow_id`, `throughput_mbps` |
| `link_util.csv` | `policy`, `link`, `util` |
| `flow_paths.csv` | `policy`, `flows`, `path` |
| `rtt.csv` | `policy`, `rtt_ms` |
| `t1_results.csv` | `bytes_received`, `seconds`, `throughput_mbps` |
| `results/<policy>/recovery.csv` | `rep`, `recovery_ms`, `lost` |
| `results/<policy>/t3_details.csv` | `rep`, `recovery_ms`, `lost` |
| `results/<policy>/timeseries.csv` | `time_s`, `throughput_mbps` |
| `results/<policy>/probe_rep<N>.csv` | `seq`, `send_ts`, `recv_ts` |

**Supported Policy Names:**

- `hop`
- `ecmp`
- `load`

These names must be used exactly as written when working with experiment results.

---

## Git Workflow

All team members must follow the same Git workflow to maintain a clean and organized repository.

1. Never work directly on the `main` branch.
2. Create a separate branch for each task.
3. Use the naming convention `yourname/task-name`.
4. Run `git pull` before starting new work.
5. Commit changes to the relevant task branch.
6. Merge changes into `main` through a Pull Request.

**Example branch names:**

```text
aymen/path-calculation
minahil/host-tracking
wajid/failure-recovery
```

---

**Project:** Software-Defined Campus Network with Dynamic Routing  
**Course:** EE-347  
**Group:** 7
