#!/usr/bin/env python3
"""F8 check: a restored link is used by NEW flows; existing flows are not rerouted.
Waits for each controller event and reports how long it took.
Run:  sudo /usr/bin/python3 tools/f8_restore_check.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Harness, REPO  # noqa: E402


def tcp_flows(h, port):
    return [f for f in h.flows()
            if f["src_host"] == "h1" and f["dst_host"] == "srv1"
            and f.get("proto") == 6 and f.get("dst_port") == port]


def show(label, flows):
    print("  %-36s %s" % (label, [("id%d" % f["id"], "-".join(f["path"]))
                                   for f in flows] or "none"))


def uses(path, link):
    pair = set(link)
    return any({path[i], path[i + 1]} == pair for i in range(len(path) - 1))


def wait_for(cond, timeout, step=0.25):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = cond()
        if r:
            return r, time.time() - t0
        time.sleep(step)
    return None, time.time() - t0


def main():
    if os.geteuid() != 0:
        sys.exit("run with sudo: sudo /usr/bin/python3 tools/f8_restore_check.py")
    h = Harness(policy="hop", results_dir=os.path.join(REPO, "results", "f8_check"))
    try:
        h.start()
        print("warm-up loss: %s%%" % h.warmup())
        h.start_iperf_server("srv1", 5201)
        h.start_iperf_client("h1", "srv1", 5201, 60,
                             os.path.join(h.results_dir, "flowA.json"))
        time.sleep(4)
        a0 = tcp_flows(h, 5201)
        show("A before failure", a0)
        if not a0:
            print("flow A not found in controller state")
            return
        link = h.pick_failure_link(a0[-1]["path"])
        print("  failing link %s-%s" % link)
        h.fail_link(*link)

        def rerouted():
            fl = tcp_flows(h, 5201)
            return fl if fl and not any(uses(f["path"], link) for f in fl) else None

        a1, dt = wait_for(rerouted, 20)
        show("A after failure (rerouted)", tcp_flows(h, 5201))
        print("  time until A left the failed link: %s" %
              ("%.2f s" % dt if a1 else "NOT within 20 s"))
        time.sleep(2)

        t_before_restore = time.time()
        t_restore = h.restore_link(*link)

        def available():
            return next((e for e in h.controller_events(t_before_restore)
                         if e["event"] == "LINK_AVAILABLE"
                         and set(e.get("link", "").split("-")) == set(link)), None)

        avail, dt = wait_for(available, 25)
        print("  LINK_AVAILABLE after restore: %s" %
              ("%.2f s" % dt if avail else "NEVER within 25 s"))
        time.sleep(2)
        a2 = tcp_flows(h, 5201)
        show("A after restore (must not change)", a2)

        h.start_iperf_server("srv1", 5202)
        h.start_iperf_client("h1", "srv1", 5202, 8,
                             os.path.join(h.results_dir, "flowB.json"))
        time.sleep(4)
        b = tcp_flows(h, 5202)
        show("B = new flow after restore", b)

        reroutes = [e for e in h.controller_events(t_before_restore)
                    if e["event"] == "FLOW_REROUTED"]
        p1 = {f["id"]: f["path"] for f in (a1 or [])}
        p2 = {f["id"]: f["path"] for f in a2}
        common = set(p1) & set(p2)
        print("\nRESULTS")
        print("  restore noticed by controller          -> %s" % ("PASS" if avail else "FAIL"))
        print("  reroutes after restore: %d               -> %s"
              % (len(reroutes), "PASS" if not reroutes else "FAIL"))
        print("  existing flows kept their paths        -> %s"
              % ("PASS" if common and all(p1[i] == p2[i] for i in common) else "FAIL"))
        print("  new flow used restored link %s-%s      -> %s"
              % (link[0], link[1],
                 "PASS" if any(uses(f["path"], link) for f in b) else "FAIL"))
    finally:
        h.stop()


if __name__ == "__main__":
    main()
