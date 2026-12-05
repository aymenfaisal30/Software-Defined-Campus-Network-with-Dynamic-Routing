#!/usr/bin/env python3
"""
F1 - Mininet topology for the SDN campus network (EE-347, Group 7).

Core:         s1, s2
Distribution: s3, s4   (each connects to both core switches)
Access:       s5, s6   (each connects to both distribution switches)

Run (needs root + Mininet, controller must be a remote OpenFlow 1.3 controller):
    sudo /usr/bin/python3 topology/campus_topo.py
Graph-only check (no root, no Mininet needed):
    python3 topology/campus_topo.py --check
"""
import argparse
import sys

# ---------------------------------------------------------------- definition
SWITCHES = ["s1", "s2", "s3", "s4", "s5", "s6"]

# (switch_a, switch_b, bandwidth_mbps, delay_ms)  -> 9 inter-switch links
# The ORDER matters: Mininet numbers ports in the order links are added.
INTER_SWITCH_LINKS = [
    ("s1", "s2", 10, 2),   # core-core
    ("s3", "s1", 10, 2),   # distribution-core
    ("s3", "s2", 10, 2),
    ("s4", "s1", 10, 2),
    ("s4", "s2", 10, 2),
    ("s5", "s3", 20, 2),   # access-distribution
    ("s5", "s4", 20, 2),
    ("s6", "s3", 20, 2),
    ("s6", "s4", 20, 2),
]

# name -> (ip, switch it is attached to)
HOSTS = {
    "h1":   ("10.0.0.1", "s5"),   # Lab A
    "h2":   ("10.0.0.2", "s5"),   # Lab B
    "h3":   ("10.0.0.3", "s6"),   # Library
    "h4":   ("10.0.0.4", "s6"),   # Hostel
    "srv1": ("10.0.0.5", "s1"),
    "srv2": ("10.0.0.6", "s2"),
}

HOST_BW_MBPS = 100
HOST_DELAY_MS = 1


def host_mac(name):
    """h1..h4 -> :01..:04, srv1 -> :05, srv2 -> :06 (fixed, easy to read)."""
    idx = list(HOSTS).index(name) + 1
    return "00:00:00:00:00:%02x" % idx


# --------------------------------------------------------------- graph check
def all_simple_paths(adj, src, dst):
    paths, stack = [], [(src, [src])]
    while stack:
        node, path = stack.pop()
        if node == dst:
            paths.append(path)
            continue
        for nxt in adj[node]:
            if nxt not in path:
                stack.append((nxt, path + [nxt]))
    return paths


def check_topology():
    adj = {s: set() for s in SWITCHES}
    for a, b, _, _ in INTER_SWITCH_LINKS:
        adj[a].add(b)
        adj[b].add(a)

    print("Switches: %d | inter-switch links: %d | hosts: %d"
          % (len(SWITCHES), len(INTER_SWITCH_LINKS), len(HOSTS)))
    attach = sorted({sw for _, sw in HOSTS.values()})
    ok = True
    for i, a in enumerate(attach):
        for b in attach[i + 1:]:
            n = len(all_simple_paths(adj, a, b))
            flag = "OK" if n >= 2 else "FAIL"
            if n < 2:
                ok = False
            print("  %s <-> %s : %2d loop-free paths  [%s]" % (a, b, n, flag))
    print("F1 check:", "PASSED" if ok else "FAILED")
    return ok


# ------------------------------------------------------------------- mininet
def build_and_run(args):
    from mininet.net import Mininet
    from mininet.node import RemoteController, OVSSwitch
    from mininet.link import TCLink
    from mininet.topo import Topo
    from mininet.cli import CLI
    from mininet.log import setLogLevel

    class CampusTopo(Topo):
        def build(self):
            for s in SWITCHES:
                self.addSwitch(s, protocols="OpenFlow13")
            for a, b, bw, delay in INTER_SWITCH_LINKS:
                self.addLink(a, b, bw=bw, delay="%dms" % delay)
            for name, (ip, sw) in HOSTS.items():
                self.addHost(name, ip=ip + "/24", mac=host_mac(name))
                self.addLink(name, sw, bw=HOST_BW_MBPS,
                             delay="%dms" % HOST_DELAY_MS)

    setLogLevel("info")
    net = Mininet(topo=CampusTopo(),
                  switch=OVSSwitch,
                  link=TCLink,
                  controller=None,
                  autoSetMacs=False,
                  build=False)
    net.addController("c0", controller=RemoteController,
                      ip=args.controller_ip, port=args.controller_port)
    net.build()
    net.start()

    print("\n*** Link / port map (use this when failing links):")
    for link in net.links:
        print("  %-10s <-> %-10s" % (link.intf1.name, link.intf2.name))

    if args.no_cli:
        net.stop()
    else:
        CLI(net)
        net.stop()


def main():
    p = argparse.ArgumentParser(description="SDN campus topology (F1)")
    p.add_argument("--check", action="store_true",
                   help="only check the graph (no Mininet, no root)")
    p.add_argument("--no-cli", action="store_true",
                   help="build, print the port map, then stop")
    p.add_argument("--controller-ip", default="127.0.0.1")
    p.add_argument("--controller-port", type=int, default=6653)
    args = p.parse_args()

    if args.check:
        sys.exit(0 if check_topology() else 1)
    build_and_run(args)


if __name__ == "__main__":
    main()
