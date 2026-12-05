"""Prints the controller's view (links and active paths) as a table."""
import argparse
import json
import os
import time
import urllib.request


def fetch(url):
    with urllib.request.urlopen(url, timeout=3) as r:
        return json.load(r)


def show(state):
    print("=== LINKS ===")
    print(f"{'LINK':<10}{'STATE':<8}{'UTILIZATION':<12}")
    for l in state["links"]:
        name = f"{l['src']}-{l['dst']}"
        bar = "#" * int(l["util"] * 10)
        print(f"{name:<10}{l['state'].upper():<8}{l['util'] * 100:5.0f}%  {bar}")

    print()
    print("=== ACTIVE FLOWS ===")
    print(f"{'ID':<4}{'FROM':<6}{'TO':<7}{'POLICY':<8}PATH")
    for f in state["flows"]:
        print(f"{f['id']:<4}{f['src_host']:<6}{f['dst_host']:<7}"
              f"{f['policy']:<8}{' -> '.join(f['path'])}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://localhost:8080/state")
    p.add_argument("--watch", action="store_true",
                   help="refresh every second")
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