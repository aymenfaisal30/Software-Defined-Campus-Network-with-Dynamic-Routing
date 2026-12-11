#!/usr/bin/env python3
"""
T3 - failure and recovery (EE-347, Group 7).

One repetition = 30 s: a 100 packets/s UDP probe stream and an iperf3 TCP
transfer, both h1 -> srv1. At t = 9 s the in-use link is read from the
controller, it is failed at t = 10 s and restored at t = 20 s.

Run (root, system python):
    sudo /usr/bin/python3 tools/t3_failure_recovery.py --policy hop --reps 10
Quick check:  ... --reps 1

Output in results/<policy>/ :
    recovery.csv     rep, recovery_ms                 (format Aymen's plots expect)
    timeseries.csv   time_s, throughput_mbps          (repetition 1)
    t3_details.csv   all T3 metrics per repetition
    probe_repN.csv, iperf_repN.json, controller.log   (raw data)
"""
import argparse
import csv
import math
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Harness, REPO  # noqa: E402

CLIENT, SERVER, SERVER_IP = "h1", "srv1", "10.0.0.5"
DURATION, FAIL_AT, RESTORE_AT = 30, 10, 20
PROBE_RATE, PROBE_PORT = 100, 9000
DETAIL_COLS = ["rep", "link", "recovery_ms", "lost", "received", "detect_ms",
               "controller_ms", "tcp_pre_mbps", "tcp_recovery_s"]


def sleep_until(t):
    delay = t - time.time()
    if delay > 0:
        time.sleep(delay)


def read_probe(path):
    rows = []
    try:
        with open(path) as fh:
            rd = csv.reader(fh)
            next(rd, None)
            for seq, sent, got in rd:
                rows.append((int(seq), float(sent), float(got)))
    except OSError:
        pass
    return rows


def probe_flow(h, sport):
    hits = [f for f in h.flows()
            if f["src_host"] == CLIENT and f["dst_host"] == SERVER
            and f.get("proto") == 17
            and f.get("src_port", f.get("sport")) == sport]
    return hits[-1] if hits else None


def analyse(h, rep, t0, t_fail, link, probe_csv, tcp_json):
    row = {c: None for c in DETAIL_COLS}
    row["rep"] = rep
    row["link"] = "-".join(link) if link else "NA"
    rows = read_probe(probe_csv)
    row["received"] = len({r[0] for r in rows})
    row["lost"] = DURATION * PROBE_RATE - row["received"]
    intervals = h.iperf_intervals(tcp_json)
    if t_fail is None:
        return row, intervals

    # recovery time = longest gap between received probe packets around the failure
    times = sorted(r[2] for r in rows)
    gaps = [b - a for a, b in zip(times, times[1:])
            if b >= t_fail and a <= t_fail + 5]
    if gaps:
        row["recovery_ms"] = round(max(gaps) * 1000, 1)

    # controller timeline: Port-Status receipt -> recovery finished
    evs = h.controller_events(t_fail - 0.5)
    ps = next((e for e in evs if e["event"] in ("PORT_STATUS", "LINK_DOWN")
               and e.get("down", True)), None)
    if ps:
        row["detect_ms"] = round((ps["t"] - t_fail) * 1000, 1)
        done = next((e for e in evs if e["event"] == "RECOVERY_DONE"
                     and e["t"] >= ps["t"]), None)
        if done:
            row["controller_ms"] = round((done["t"] - ps["t"]) * 1000, 1)

    # TCP: time to get back to 90% of the pre-failure rate
    fail_rel = t_fail - t0
    pre = [m for end, m in intervals if 4 <= end <= fail_rel - 0.5]
    if pre:
        base = sum(pre) / len(pre)
        row["tcp_pre_mbps"] = round(base, 2)
        for end, m in intervals:
            if end > fail_rel and m >= 0.9 * base:
                row["tcp_recovery_s"] = round(end - fail_rel, 1)
                break
    return row, intervals


def bin_1s(intervals):
    """Average the 0.5 s iperf samples into 1 s bins (iperf3 timing jitters on a 1-CPU VM)."""
    bins = {}
    for t, m in intervals:
        bins.setdefault(int(math.ceil(round(t, 1) - 1e-9)), []).append(m)
    return [(k, sum(v) / len(v)) for k, v in sorted(bins.items())]


def run_rep(h, rep):
    rdir = h.results_dir
    probe_csv = os.path.join(rdir, "probe_rep%d.csv" % rep)
    tcp_json = os.path.join(rdir, "iperf_rep%d.json" % rep)
    tcp_port = 5201 + (rep - 1) % 10               # iperf3 ports 5201-5210
    sport = 40000 + rep                            # new UDP flow every repetition
    probe = os.path.join(REPO, "tools", "t3_probe.py")
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    h.start_iperf_server(SERVER, tcp_port)
    rx = h.host(SERVER).popen(
        ["python3", probe, "recv", "--port", str(PROBE_PORT),
         "--duration", str(DURATION + 3), "--out", probe_csv], **quiet)
    time.sleep(1)
    t0 = time.time()
    tx = h.host(CLIENT).popen(
        ["python3", probe, "send", "--dst", SERVER_IP, "--port", str(PROBE_PORT),
         "--sport", str(sport), "--rate", str(PROBE_RATE),
         "--count", str(DURATION * PROBE_RATE)], **quiet)
    tcp = h.start_iperf_client(CLIENT, SERVER, tcp_port, DURATION, tcp_json)
    h._procs.extend([rx, tx])

    link, t_fail, failed = None, None, False
    try:
        sleep_until(t0 + FAIL_AT - 1)              # t = 9 s: read the in-use link
        flow = probe_flow(h, sport)
        if flow is None:
            print("  rep %d: probe flow not found in controller state" % rep)
        else:
            link = h.pick_failure_link(flow["path"])
            sleep_until(t0 + FAIL_AT)              # t = 10 s: fail it
            t_fail = h.fail_link(*link)
            failed = True
            sleep_until(t0 + RESTORE_AT)           # t = 20 s: restore it
            h.restore_link(*link)
            failed = False
    finally:
        if failed:
            h.restore_link(*link)
        sleep_until(t0 + DURATION + 1)
        for p in (tx, rx, tcp):
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
    return analyse(h, rep, t0, t_fail, link, probe_csv, tcp_json)


def main():
    ap = argparse.ArgumentParser(description="T3 failure and recovery")
    ap.add_argument("--policy", choices=["hop", "ecmp", "load"], default="hop")
    ap.add_argument("--reps", type=int, default=10)
    args = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("run with sudo: sudo /usr/bin/python3 tools/t3_failure_recovery.py")
    if args.policy == "load":
        print("NOTE: the load-aware policy (F6) is not part of flows.py yet, so the "
              "controller still routes by hop count. Use this only after F6 is merged.")

    h = Harness(policy=args.policy)
    details = []
    try:
        h.start()
        print("switches connected, warm-up loss: %s%%" % h.warmup())
        for rep in range(1, args.reps + 1):
            row, intervals = run_rep(h, rep)
            details.append(row)
            if rep == 1:
                h.write_csv("timeseries_raw.csv", ["time_s", "throughput_mbps"],
                            [(round(t, 2), round(m, 3)) for t, m in intervals])
                h.write_csv("timeseries.csv", ["time_s", "throughput_mbps"],
                            [(t, round(m, 3)) for t, m in bin_1s(intervals)])
            h.write_csv("recovery.csv", ["rep", "recovery_ms"],
                        [(r["rep"], r["recovery_ms"]) for r in details
                         if r["recovery_ms"] is not None])
            h.write_csv("t3_details.csv", DETAIL_COLS,
                        [[r[c] for c in DETAIL_COLS] for r in details])
            print("rep %d: link=%s recovery=%s ms lost=%s controller=%s ms tcp_back=%s s"
                  % (rep, row["link"], row["recovery_ms"], row["lost"],
                     row["controller_ms"], row["tcp_recovery_s"]))
            time.sleep(3)
    finally:
        h.write_csv("marks.csv", ["t", "name"], h.marks)
        h.stop()
    print("results written to", h.results_dir)


if __name__ == "__main__":
    main()
