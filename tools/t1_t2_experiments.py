
import argparse
import copy
import csv
import json
import time
import re
from pathlib import Path
from collections import defaultdict

from harness import Harness


POLICIES = ["hop", "ecmp", "load"]

FLOW_PAIRS = [
    ("h1", "srv1"),
    ("h3", "srv2"),
    ("h2", "srv1"),
    ("h4", "srv2"),
    ("h1", "srv2"),
    ("h3", "srv1")
]


class ExperimentRunner:

    def __init__(self, quick=False):

        self.quick = quick

        self.repetitions = 1 if quick else 5
        self.t1_repetitions = 1 if quick else 10
        self.duration = 20 if quick else 30

        folder = "quick_test" if quick else "final"

        self.results = Path("results") / folder
        self.results.mkdir(parents=True, exist_ok=True)

        self.throughput_rows = []
        self.flow_rows = []
        self.util_rows = []
        self.rtt_rows = []
        self.t1_rows = []
        self.simultaneous_rows = []
        self.path_rows = []

        self.util_samples = defaultdict(list)

        if not self.quick:
            self.load_previous_results()

    # ========================================
    # CSV OUTPUT
    # ========================================

    def load_previous_results(self):

        files = {
            "throughput_runs.csv": "throughput_rows",
            "flow_throughput.csv": "flow_rows",
            "rtt.csv": "rtt_rows",
            "t1_results.csv": "t1_rows",
            "simultaneous_runs.csv": "simultaneous_rows",
            "flow_paths.csv": "path_rows"
        }

        for filename, attribute in files.items():

            path = self.results / filename

            if path.exists():

                with open(path) as fh:
                    reader = csv.reader(fh)
                    next(reader, None)
                    setattr(self, attribute, list(reader))

        path = self.results / "link_util.csv"

        if path.exists():

            with open(path) as fh:

                for row in csv.DictReader(fh):

                    policy = row["policy"]
                    link = row["link"]

                    # Approximate previous sample counts
                    weight = sum(
                        max(1, 30 - 3 * (int(r[1]) - 1))
                        for r in self.throughput_rows
                        if r[0] == policy
                    )

                    self.util_samples[(policy, link)].extend(
                        [float(row["util"])] * max(1, weight)
                    )

        print(
            f"RESUMED: {len(self.t1_rows)} T1, "
            f"{len(self.throughput_rows)} staggered, "
            f"{len(self.simultaneous_rows)} simultaneous runs",
            flush=True
        )

    def already_completed(self, policy, count, rep,
                          simultaneous=False):

        rows = (
            self.simultaneous_rows
            if simultaneous
            else self.throughput_rows
        )

        return any(
            r[0] == policy
            and int(r[1]) == count
            and int(r[2]) == rep
            for r in rows
        )

    def write_csv(self, filename, header, rows):

        path = self.results / filename

        with open(path, "w", newline="") as fh:

            writer = csv.writer(fh)
            writer.writerow(header)
            writer.writerows(rows)

    def save_results(self):

        self.write_csv(
            "throughput_runs.csv",
            ["policy", "flows", "rep",
             "throughput_mbps"],
            self.throughput_rows
        )

        self.write_csv(
            "flow_throughput.csv",
            ["policy", "flow_id",
             "throughput_mbps"],
            self.flow_rows
        )

        self.util_rows = [
            [policy, link, sum(values) / len(values)]
            for (policy, link), values
            in sorted(self.util_samples.items())
            if values
        ]

        self.write_csv(
            "link_util.csv",
            ["policy", "link", "util"],
            self.util_rows
        )

        self.write_csv(
            "rtt.csv",
            ["policy", "rtt_ms"],
            self.rtt_rows
        )

        self.write_csv(
            "t1_results.csv",
            ["rep", "bytes_received",
             "throughput_mbps", "seconds"],
            self.t1_rows
        )

        self.write_csv(
            "simultaneous_runs.csv",
            ["policy", "flows", "rep",
             "throughput_mbps"],
            self.simultaneous_rows
        )

        self.write_csv(
            "flow_paths.csv",
            ["policy", "flows", "rep",
             "flow_id", "path"],
            self.path_rows
        )

    # ========================================
    # READ IPERF JSON RESULTS
    # ========================================

    def read_iperf(self, path):

        with open(path) as fh:
            data = json.load(fh)

        if "error" in data:
            raise RuntimeError(data["error"])

        received = data["end"]["sum_received"]

        return {
            "mbps": received["bits_per_second"] / 1e6,
            "bytes": received["bytes"],
            "seconds": received["seconds"]
        }

    # ========================================
    # MEASURE ROUND TRIP TIMES
    # ========================================

    def measure_rtt(self, h, policy):

        for src, dst in FLOW_PAIRS:

            output = h.host(src).cmd(
                f"ping -c 5 -i 0.2 -W 2 "
                f"{h.host(dst).IP()}"
            )

            matches = re.findall(
                r"time=([\d.]+)\s*ms",
                output
            )

            for value in matches:

                self.rtt_rows.append(
                    [policy, float(value)]
                )

    # ========================================
    # T1: NORMAL OPERATION
    # ========================================

    def run_t1(self, h):

        print("\n===== T1: NORMAL OPERATION =====",
              flush=True)

        for rep in range(1, self.t1_repetitions + 1):

            if any(int(row[0]) == rep for row in self.t1_rows):
                continue

            port = 5201

            server = h.start_iperf_server(
                "srv1", port
            )

            time.sleep(1)

            output = self.results / f"t1_rep{rep}.json"

            size = 5_000_000 if self.quick else 50_000_000

            try:

                with open(output, "w") as fh:

                    client = h.host("h1").popen(
                        [
                            "iperf3",
                            "-c", h.host("srv1").IP(),
                            "-p", str(port),
                            "-n", str(size),
                            "-J"
                        ],
                        stdout=fh
                    )

                    h._procs.append(client)

                    client.wait(timeout=180)

                    if client.returncode != 0:
                        raise RuntimeError("T1 iperf failed")

                result = self.read_iperf(output)

                self.t1_rows.append([
                    rep,
                    result["bytes"],
                    result["mbps"],
                    result["seconds"]
                ])

                print(
                    f"T1 Rep {rep}: "
                    f"{result['mbps']:.2f} Mbps",
                    flush=True
                )

                self.save_results()

            finally:

                if server.poll() is None:
                    server.terminate()
                    server.wait()

            time.sleep(2)

    # ========================================
    # T2: CONCURRENT TCP FLOWS
    # ========================================

    def run_t2_once(self, h, policy, count,
               rep, simultaneous=False):

        mode = "simultaneous" if simultaneous else "staggered"

        prefix = f"{policy}_{count}_{rep}_{mode}"

        print(
            f"\nT2 | {policy} | {count} flows "
            f"| Rep {rep} | {mode}",
            flush=True
        )

        # Allow old flows and utilization to decay
        time.sleep(16)

        servers = []
        clients = []
        output_files = []

        pairs = FLOW_PAIRS[:count]

        try:

            # Separate port for every TCP flow
            for i, (src, dst) in enumerate(pairs):

                port = self.base_port + i

                server = h.start_iperf_server(
                    dst, port
                )

                servers.append(server)

            time.sleep(1)

            # Start all traffic generators
            for i, (src, dst) in enumerate(pairs):

                port = self.base_port + i

                output = self.results / (
                    f"{prefix}_flow{i + 1}.json"
                )

                client = h.start_iperf_client(
                    src,
                    dst,
                    port,
                    self.duration,
                    str(output)
                )

                clients.append(client)
                output_files.append(output)

                if (
                    not simultaneous
                    and i < count - 1
                ):
                    time.sleep(3)

            # Sample utilization during concurrent traffic
            active_paths = {}

            deadline = time.monotonic() + 90

            while any(
                p.poll() is None for p in clients
            ):

                if time.monotonic() > deadline:
                    raise RuntimeError("T2 client timeout")

                state = h.read_state()

                all_active = all(
                    p.poll() is None for p in clients
                )

                if all_active and not simultaneous:

                    for link in state.get("links", []):

                        key = (policy, link["link"])

                        self.util_samples[key].append(
                            link["util"]
                        )

                for flow in state.get("flows", []):

                    if flow.get("proto") != 6:
                        continue

                    port = flow.get("dst_port")

                    if port in range(self.base_port, self.base_port + count):

                        active_paths[port] = (
                            "-".join(flow["path"])
                        )

                time.sleep(1)

            if any(p.returncode != 0 for p in clients):
                raise RuntimeError("One or more T2 clients failed")

            total = 0.0

            for i, output in enumerate(output_files):

                result = self.read_iperf(output)

                mbps = result["mbps"]

                total += mbps

                if not simultaneous:

                    self.flow_rows.append([
                        policy,
                        f"{count}_{rep}_{i + 1}",
                        mbps
                    ])

                self.path_rows.append([
                    policy,
                    count,
                    rep,
                    f"{mode}_{i + 1}",
                    active_paths.get(self.base_port + i, "")
                ])

                print(
                    f"Flow {i + 1}: {mbps:.2f} Mbps",
                    flush=True
                )

            row = [policy, count, rep, total]

            if simultaneous:
                self.simultaneous_rows.append(row)
            else:
                self.throughput_rows.append(row)

            print(
                f"Aggregate throughput: "
                f"{total:.2f} Mbps",
                flush=True
            )

            self.save_results()

        finally:

            for process in clients + servers:

                if process.poll() is None:
                    process.terminate()
                    process.wait()

    # ========================================
    # RUN ALL EXPERIMENTS
    # ========================================

    def run_t2(self, h, policy, count,
               rep, simultaneous=False):

        if self.already_completed(
            policy, count, rep, simultaneous
        ):
            print(
                f"SKIPPING completed: {policy}, "
                f"{count} flows, rep {rep}, "
                f"simultaneous={simultaneous}",
                flush=True
            )
            return

        attributes = [
            "throughput_rows",
            "flow_rows",
            "simultaneous_rows",
            "path_rows",
            "util_samples"
        ]

        for attempt in range(1, 4):

            snapshot = {
                name: copy.deepcopy(getattr(self, name))
                for name in attributes
            }

            self.base_port = (
                5301 + count * 100 + rep * 10
                + (1000 if simultaneous else 0)
                + (attempt - 1) * 10000
            )

            try:

                self.run_t2_once(
                    h, policy, count, rep, simultaneous
                )

                return

            except Exception as error:

                for name, value in snapshot.items():
                    setattr(self, name, value)

                self.save_results()

                print(
                    f"Attempt {attempt}/3 failed: {error}",
                    flush=True
                )

                if attempt == 3:
                    raise

                print("Retrying experiment", flush=True)
                time.sleep(5)

    def run(self):

        for policy in POLICIES:

            pending = any(
                not self.already_completed(policy, n, r)
                for n in [2, 4, 6]
                for r in range(1, self.repetitions + 1)
            )

            pending_sim = any(
                not self.already_completed(policy, 4, r, True)
                for r in range(1, self.repetitions + 1)
            )

            pending_t1 = (
                policy == "hop"
                and len(self.t1_rows) < self.t1_repetitions
            )

            if not (pending or pending_sim or pending_t1):
                print(f"SKIPPING completed policy: {policy}",
                      flush=True)
                continue

            print(f"===== RESUMING {policy.upper()} =====",
                  flush=True)

            h = Harness(
                policy=policy,
                results_dir=str(self.results / policy)
            )

            try:

                h.start()

                loss = h.warmup()

                if loss != 0:
                    time.sleep(5)
                    loss = h.warmup()

                print(f"PingAll loss: {loss}%", flush=True)

                if loss != 0:
                    raise RuntimeError("Connectivity failed")

                if not any(
                    row[0] == policy for row in self.rtt_rows
                ):
                    self.measure_rtt(h, policy)

                if pending_t1:
                    self.run_t1(h)

                for count in [2, 4, 6]:

                    for rep in range(
                        1, self.repetitions + 1
                    ):
                        self.run_t2(h, policy, count, rep)

                for rep in range(
                    1, self.repetitions + 1
                ):
                    self.run_t2(
                        h, policy, 4, rep,
                        simultaneous=True
                    )

            finally:

                self.save_results()
                h.stop()

        print("ALL EXPERIMENTS COMPLETED", flush=True)
        print(f"Results: {self.results}", flush=True)


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--quick",
        action="store_true"
    )

    args = parser.parse_args()

    runner = ExperimentRunner(
        quick=args.quick
    )

    runner.run()
