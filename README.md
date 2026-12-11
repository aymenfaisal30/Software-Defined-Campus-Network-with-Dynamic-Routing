# Software-Defined-Campus-Network-with-Dynamic-Routing

EE-347, Group 7

An emulated campus network managed by a central SDN controller. The controller discovers the topology with LLDP, tracks hosts, computes paths with Dijkstra's algorithm, installs OpenFlow rules along each path, and reroutes active flows when a link fails. Three routing policies are compared: 
1.hop-count
2.ECMP  
3.load-aware.

Team
Name	Registration No.	Main responsibility
Aymen Faisal	00000575366	Path calculation (F4), REST API and CLI viewer (F9), UDP probe tool, analysis and plots, README
Minahil Fatima	00000541544	Discovery (F2), host tracking and ARP (F3), load-aware policy (F6), controller integration, T1 and T2
Wajid Ali Khan	00000546748	Topology (F1), flow installer (F5), failure recovery and restoration (F7, F8), experiment harness, T3

What it does
Discovers switches and links automatically with LLDP probes.
Learns hosts and answers ARP requests at the controller.
Calculates a path for every new flow (Dijkstra).
Installs forward and reverse OpenFlow rules on every switch of the path.
Recovers from link failures by installing new rules for the affected flows, then removing the old ones.
Shows link status, active paths, events and OpenFlow counters through a REST API and a CLI viewer.

Network
Item	Value
Switches	6: s1, s2 (core), s3, s4 (distribution), s5, s6 (access)
Inter-switch links	9
Hosts	6 (4 clients, 2 servers)
Link speeds	10 Mbps core and distribution-to-core, 20 Mbps access-to-distribution, 100 Mbps host links
Emulation	Mininet and Open vSwitch on Ubuntu
Controller framework	OS-Ken (Ryu-compatible)
Routing policies
Policy	Link cost	Tie-breaking
hop	1 per link	Lowest switch name
ecmp	1 per link	Hash of the flow 5-tuple picks among equal paths
load	1 + 9 x smoothed utilization	Same function as the others, only the weights change

Access switches (s5, s6) can only be the first or last switch of a path. Utilization comes from port statistics polled every 2 s and smoothed with an EWMA (alpha 0.5).

Repository structure
controller/    routing.py, discovery.py, discovery_f2.py, policy_load.py, flows.py, campus_controller.py
topology/      campus_topo.py (Mininet topology)
api/           rest_api.py, cli_viewer.py
tools/         harness.py, t1_t2_experiments.py, t1_verified.py, t3_failure_recovery.py, t3_probe.py,
               udp_sender.py, udp_receiver.py
analysis/      plots.py (figures in analysis/figures, tables in analysis/tables)
tests/         test_routing.py
results/       final/ (T1, T2), hop/ (T3), evidence/ (logs, flow tables, counters), t1_verified/
data/sample/   sample files for testing without the emulation
docs/          report and slides
Requirements
Python 3.10 or newer, with pip install networkx pytest pandas matplotlib flask
For the full emulation (Ubuntu only): Mininet, Open vSwitch, iperf3 and OS-Ken
Setup
git clone https://github.com/aymenfaisal30/Software-Defined-Campus-Network-with-Dynamic-Routing.git
cd Software-Defined-Campus-Network-with-Dynamic-Routing
python -m venv venv
venv\Scripts\activate           # Windows
source venv/bin/activate        # Linux
pip install networkx pytest pandas matplotlib flask
How to run

On any computer (no Mininet needed)

Task	Command
Unit tests for path calculation	python -m pytest tests -v
Graphs and tables from results/	python analysis/plots.py
REST API	python api/rest_api.py
Status screen, refreshing every second	python api/cli_viewer.py --watch
UDP probe, receiver then sender	python tools/udp_receiver.py --out probe.csv and python tools/udp_sender.py --ip 127.0.0.1 --duration 5

On Ubuntu (root, system Python, not a venv)

Task	Command
Smoke test of the harness	sudo /usr/bin/python3 tools/harness.py --smoke
T1 and T2 experiments	sudo /usr/bin/python3 tools/t1_t2_experiments.py --help
T3 failure recovery	sudo /usr/bin/python3 tools/t3_failure_recovery.py --policy hop --reps 10

The controller writes its live state to /tmp/sdn_state.json every 0.5 s. The REST API reads that file (set SDN_STATE_FILE to change the path). If the file does not exist, the API serves the sample data and labels it "sample (controller not running)".

Results

T1: normal operation

Measure	Result
50 MB TCP transfers	10 of 10 completed, mean 9.55 Mbps (95.5% of a 10 Mbps link)
Ping loss	0%
Topology discovery time	0.276 s
First-packet RTT / steady RTT	21.7 ms / 12.5 ms (about 9 ms extra)
SHA-256 checksum	Matched in a separate transfer test

T2: load-aware gain in total throughput (staggered flows, 5 repetitions)

Flows	vs hop-count	vs ECMP	+50% objective
2	-2.0%	-2.1%	Not met
4	+69.8%	+34.0%	Met
6	+33.4%	-2.0%	Not met
4, simultaneous	+98.9%	+24.0%	Met

Jain's fairness index at 4 flows: 0.999 (load-aware), 0.838 (ECMP), 0.746 (hop-count). RTT is 12.4 to 12.8 ms for all three policies.

The 10 Mbps links limit the results. All traffic to the servers crosses four 10 Mbps links, so the network tops out near 40 Mbps. Hop-count always uses s3 and so only two of those links. With 2 flows there is nothing to improve, and with 6 flows ECMP and load-aware both reach about 40 Mbps, so +50% over hop-count is not possible.

T3: link failure (hop-count, 10 repetitions)

Measure	Result
Recovery time (longest probe gap after failure)	Median 192 ms, mean 467 ms, min 153 ms, max 2135 ms
Repetitions under 1 s	9 of 10
Probe packets lost	About 70 of 3000 per repetition
Controller-side rerouting	6 ms in a single-flow test, 58 to 350 ms in the T3 runs

Most of the lost packets were already queued behind the TCP flow on the 10 Mbps link, and that queue is dropped when the link goes down.

Known limitations
T4 (class-based routing) was optional and was not done.
T3 for ECMP and load-aware is still running. The T3 data in results/hop/ was measured with the standalone controller on Ryu, while T1 and T2 used the integrated OS-Ken controller.
On the merged controller, one T3 repetition ended with every link timing out on LLDP. Discovery is being checked.
One T3 repetition (2135 ms) is unexplained.
The OpenFlow capture in results/evidence/ has no Flow-Mod messages, so its counts are partial. They are reported separately from the controller's own counters (36 Flow-Mod, 24 Flow-Removed).
The F9 screen has been tested with a file in the controller's format, and a live test on Ubuntu is still pending.
Result file formats
File	Columns used by plots.py
throughput_runs.csv, simultaneous_runs.csv	policy, flows, throughput_mbps
flow_throughput.csv	policy, flow_id, throughput_mbps
link_util.csv	policy, link, util
flow_paths.csv	policy, flows, path
rtt.csv	policy, rtt_ms
t1_results.csv	bytes_received, seconds, throughput_mbps
results/<policy>/recovery.csv, t3_details.csv	rep, recovery_ms, lost
results/<policy>/timeseries.csv	time_s, throughput_mbps
results/<policy>/probe_rep<N>.csv	seq, send_ts, recv_ts

Policy names are exactly hop, ecmp and load.

Git workflow
Never work directly on main.
One branch per task, named yourname/task-name.
Run git pull before starting work.
Merge through a pull request.
