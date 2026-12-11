#!/usr/bin/env python3
"""
Experiment harness driver (EE-347, Group 7).

Starts the Ryu controller and the Mininet campus network, waits until all
6 switches are connected, and offers helpers the scenario scripts use:
iperf3 servers/clients, link fail/restore, controller state, CSV output.

Run (root needed for Mininet, system python, NOT the venv):
    sudo /usr/bin/python3 tools/harness.py --smoke
Ryu is started from ~/ryu-venv automatically (override with RYU_MANAGER=...).
"""
import argparse
import csv
import getpass
import json
import os
import pwd
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "topology"))
STATE_FILE = os.environ.get("SDN_STATE_FILE", "/tmp/sdn_state.json")


def _user_home():
    user = os.environ.get("SUDO_USER") or getpass.getuser()
    return pwd.getpwnam(user).pw_dir


RYU_MANAGER = os.environ.get(
    "RYU_MANAGER", os.path.join(_user_home(), "ryu-venv", "bin", "ryu-manager"))
# Python that has os_ken installed (the venv), used to start the controller
RYU_PYTHON = os.environ.get(
    "RYU_PYTHON", os.path.join(os.path.dirname(RYU_MANAGER), "python"))


class Harness(object):
    def __init__(self, policy="hop", results_dir=None,
                 controller_ip="127.0.0.1", controller_port=6653):
        self.policy = policy
        self.results_dir = results_dir or os.path.join(REPO, "results", policy)
        os.makedirs(self.results_dir, exist_ok=True)
        self.controller_ip = controller_ip
        self.controller_port = controller_port
        self.net = None
        self.ctrl = None
        self._procs = []
        self.marks = []                       # (time, name) set by the scenario

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self.start_controller()
        self.start_network()

    def start_controller(self):

        if os.path.exists(STATE_FILE):
            os.remove(STATE_FILE)

        env = os.environ.copy()
        env["ROUTING_POLICY"] = self.policy
        env["SDN_STATE_FILE"] = STATE_FILE

        command = (
            "import logging; "
            "from os_ken.base import app_manager; "
            "from os_ken import cfg; "
            "logging.basicConfig(level=logging.INFO); "
            "cfg.CONF(args=['--ofp-tcp-listen-port', "
            f"'{self.controller_port}', "
            "'--ofp-listen-host', "
            f"'{self.controller_ip}']); "
            "app_manager.AppManager.run_apps("
            "['controller.campus_controller', "
            "'os_ken.controller.ofp_handler'])"
        )

        logfile = os.path.join(
            self.results_dir, "controller.log"
        )

        with open(logfile, "w") as fh:
            self.ctrl = subprocess.Popen(
                [RYU_PYTHON, "-c", command],
                stdout=fh,
                stderr=subprocess.STDOUT,
                cwd=REPO,
                env=env
            )

        time.sleep(3)

        if self.ctrl.poll() is not None:
            raise RuntimeError(
                "Controller failed. Check " + logfile
            )

    def start_network(self):
        import campus_topo as ct
        from mininet.net import Mininet
        from mininet.node import RemoteController, OVSSwitch
        from mininet.link import TCLink
        from mininet.topo import Topo
        from mininet.log import setLogLevel

        class CampusTopo(Topo):
            def build(self):
                for s in ct.SWITCHES:
                    self.addSwitch(s, protocols="OpenFlow13")
                for a, b, bw, delay in ct.INTER_SWITCH_LINKS:
                    self.addLink(a, b, bw=bw, delay="%dms" % delay)
                for name, (ip, sw) in ct.HOSTS.items():
                    self.addHost(name, ip=ip + "/24", mac=ct.host_mac(name))
                    self.addLink(name, sw, bw=ct.HOST_BW_MBPS,
                                 delay="%dms" % ct.HOST_DELAY_MS)

        setLogLevel("warning")
        self.net = Mininet(topo=CampusTopo(), switch=OVSSwitch, link=TCLink,
                           controller=None, autoSetMacs=False, build=False)
        self.net.addController("c0", controller=RemoteController,
                               ip=self.controller_ip, port=self.controller_port)
        self.net.build()
        self.net.start()
        deadline = time.time() + 30
        while time.time() < deadline:
            if all(s.connected() for s in self.net.switches):
                time.sleep(8)
                return
            time.sleep(0.5)
        raise RuntimeError("switches did not connect to the controller in 30 s")

    def stop(self):
        for p in self._procs:
            if p.poll() is None:
                p.terminate()
        if self.net:
            self.net.stop()
        if self.ctrl and self.ctrl.poll() is None:
            self.ctrl.terminate()
            try:
                self.ctrl.wait(5)
            except subprocess.TimeoutExpired:
                self.ctrl.kill()
        subprocess.call(["mn", "-c"], stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL)
        user = os.environ.get("SUDO_USER")          # results were written as root
        if user:
            subprocess.call(["chown", "-R", user, os.path.join(REPO, "results")])

    # ------------------------------------------------------------- helpers
    def host(self, name):
        return self.net.get(name)

    def warmup(self):
        """All-pairs ping; returns the packet-loss percentage."""
        return self.net.pingAll(timeout=2)

    def mark(self, name):
        t = time.time()
        self.marks.append((t, name))
        return t

    # --- iperf3
    def start_iperf_server(self, host_name, port):
        p = self.host(host_name).popen(
            ["iperf3", "-s", "-1", "-p", str(port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._procs.append(p)
        return p

    def start_iperf_client(self, client, server, port, seconds, out_json):
        """TCP client, 0.5 s report interval, JSON written to out_json."""
        fh = open(out_json, "w")
        p = self.host(client).popen(
            ["iperf3", "-c", self.host(server).IP(), "-p", str(port),
             "-t", str(seconds), "-i", "0.5", "-J"],
            stdout=fh, stderr=subprocess.STDOUT)
        self._procs.append(p)
        return p

    @staticmethod
    def iperf_intervals(json_path):
        """[(time_s, throughput_mbps), ...] from an iperf3 JSON file."""
        try:
            with open(json_path) as fh:
                data = json.load(fh)
            return [(iv["sum"]["end"], iv["sum"]["bits_per_second"] / 1e6)
                    for iv in data["intervals"]]
        except (OSError, ValueError, KeyError):
            return []

    # --- link control (this is what makes the controller see Port-Status)
    def fail_link(self, a, b):
        t = self.mark("link_down_%s_%s" % (a, b))   # time taken before the command runs
        self.net.configLinkStatus(a, b, "down")
        return t

    def restore_link(self, a, b):
        t = self.mark("link_up_%s_%s" % (a, b))
        self.net.configLinkStatus(a, b, "up")
        return t

    # --- controller state (written by FlowApp every 0.5 s)
    def read_state(self):
        try:
            with open(STATE_FILE) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {"flows": [], "events": [], "stats": {}}

    def flows(self):
        return self.read_state().get("flows", [])

    def find_flow(self, src_host, dst_host, proto=6):
        hits = [f for f in self.flows()
                if f["src_host"] == src_host and f["dst_host"] == dst_host
                and f.get("proto") == proto]
        return hits[-1] if hits else None

    @staticmethod
    def pick_failure_link(path):
        """An in-use inter-switch link whose loss leaves the network connected."""
        return (path[1], path[2]) if len(path) >= 3 else (path[0], path[1])

    def controller_events(self, since=0.0):
        return [e for e in self.read_state().get("events", []) if e["t"] >= since]

    # --- results
    def write_csv(self, name, header, rows):
        path = os.path.join(self.results_dir, name)
        with open(path, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)
        return path


# ----------------------------------------------------------------- smoke test
def main():
    p = argparse.ArgumentParser(description="SDN experiment harness")
    p.add_argument("--smoke", action="store_true",
                   help="start everything, ping, fail and restore one link")
    p.add_argument("--policy", default="hop")
    args = p.parse_args()
    if os.geteuid() != 0:
        sys.exit("run with sudo: sudo /usr/bin/python3 tools/harness.py --smoke")

    h = Harness(policy=args.policy)
    try:
        h.start()
        print("switches connected")
        if args.smoke:
            print("pingAll loss: %s%%" % h.warmup())
            h1 = h.host("h1")
            print(h1.cmd("ping -c 3 -i 0.2 -W 1 10.0.0.5").strip().splitlines()[-2:])
            time.sleep(1)
            flow = h.find_flow("h1", "srv1", proto=1)
            print("ICMP flow h1->srv1:", flow)
            if flow:
                a, b = h.pick_failure_link(flow["path"])
                print("failing link %s-%s" % (a, b))
                h.fail_link(a, b)
                time.sleep(1.5)
                print("flow after failure:", h.find_flow("h1", "srv1", proto=1))
                print(h1.cmd("ping -c 3 -i 0.2 -W 1 10.0.0.5").strip().splitlines()[-2:])
                h.restore_link(a, b)
                time.sleep(1)
            for e in h.controller_events(0)[-12:]:
                print(e)
    finally:
        h.stop()


if __name__ == "__main__":
    main()
