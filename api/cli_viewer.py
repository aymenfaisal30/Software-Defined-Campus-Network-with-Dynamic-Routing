"""Prints the controller's view (link status, active paths, events) as a table.

    python api/cli_viewer.py            # print once
    python api/cli_viewer.py --watch    # refresh every second
"""
import argparse
import json
import os
import time
import urllib.request

# The 9 physical inter-switch links of the campus topology.
PHYSICAL_LINKS = [("s1", "s2"), ("s3", "s1"), ("s3", "s2"), ("s4", "s1"),
                  ("s4", "s2"), ("s5", "s3"), ("s5", "s4"), ("s6", "s3"),
                  ("s6", "s4")]


def fetch(url):
    with urllib.request.urlopen(url, timeout=3) as r:
        return json.load(r)


def link_table(state):
    """A link is DOWN when the controller no longer reports it (or marks it down)."""
    util, down = {}, set()
    for l in state.get("links", []):
        pair = (l["src"], l["dst"])
        if l.get("state", "up") == "down":
            down.add(frozenset(pair))
        else:
            util[pair] = l.get("util", 0.0)
    rows = []
    for a, b in PHYSICAL_LINKS:
        seen = (a, b) in util or (b, a) in util
        is_up = seen and frozenset((a, b)) not in down
        rows.append((f"{a}-{b}", is_up, util.get((a, b)), util.get((b, a))))
    return rows


def pct(v):
    return "   -" if v is None else f"{v * 100:4.0f}%"


def show(state):
    age = ""
    if "timestamp" in state:
        age = f" | updated {time.time() - state['timestamp']:.1f} s ago"
    print(f"Policy: {state.get('policy', '?')} | data: {state.get('source', '?')}{age}")
    print()
    print("=== LINKS ===")
    print(f"{'LINK':<8}{'STATE':<7}{'UTIL fwd':<10}{'UTIL back':<10}")
    for name, is_up, f, b in link_table(state):
        state_txt = "UP" if is_up else "DOWN"
        bar = "#" * int((max(f or 0, b or 0)) * 10) if is_up else ""
        print(f"{name:<8}{state_txt:<7}{pct(f):<10}{pct(b):<10}{bar}")

    print()
    print("=== ACTIVE FLOWS ===")
    print(f"{'ID':<5}{'FROM':<6}{'TO':<7}{'POLICY':<8}PATH")
    flows = state.get("flows", [])
    for f in flows:
        print(f"{f['id']:<5}{f['src_host']:<6}{f['dst_host']:<7}"
              f"{f.get('policy', ''):<8}{' -> '.join(f['path'])}")
    if not flows:
        print("(no active flows)")

    events = state.get("events", [])[-6:]
    if events:
        print()
        print("=== RECENT EVENTS ===")
        for e in events:
            rest = " ".join(f"{k}={v}" for k, v in e.items() if k not in ("t", "event"))
            print(f"{time.strftime('%H:%M:%S', time.localtime(e['t']))}  {e['event']:<16}{rest}")

    s = state.get("stats")
    if s:
        print()
        print("OpenFlow messages: " + " | ".join(f"{k}={v}" for k, v in s.items()))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:8080/state")
    p.add_argument("--watch", action="store_true", help="refresh every second")
    a = p.parse_args()

    while True:
        try:
            state = fetch(a.url)
        except Exception as e:
            print(f"Cannot reach the API at {a.url}: {e}")
            if not a.watch:
                return
        else:
            if a.watch:
                os.system("cls" if os.name == "nt" else "clear")
            show(state)
        if not a.watch:
            return
        time.sleep(1)


if __name__ == "__main__":
    main()