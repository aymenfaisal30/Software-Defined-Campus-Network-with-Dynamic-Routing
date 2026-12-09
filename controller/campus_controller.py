
import os
import json
from os_ken.lib import hub
import time

from os_ken.controller import ofp_event
from os_ken.controller.handler import (
    MAIN_DISPATCHER,
    DEAD_DISPATCHER,
    set_ev_cls
)
from os_ken.lib.packet import packet, ipv4

from controller import discovery
from controller.policy_load import LoadPolicy
from controller.routing import compute_path
from controller.flows import FlowInstaller


# ==========================================
# DYNAMIC TOPOLOGY ADAPTER
# ==========================================

class DynamicTopologyView:

    def __init__(self, controller):
        self.controller = controller
        self._down = set()

    @property
    def hosts(self):
        return self.controller.hosts

    def host(self, ip):
        return self.hosts.get(ip)

    def host_name(self, ip):
        host = self.host(ip)
        return host[0] if host else ip

    def is_up(self, a, b):

        return (
            (a, b) in self.controller.link_ports
            and (b, a) in self.controller.link_ports
            and frozenset((a, b)) not in self._down
            and int(a[1:]) in self.controller.datapaths
            and int(b[1:]) in self.controller.datapaths
        )

    def has_link(self, a, b):
        return (
            (a, b) in self.controller.link_ports
            or (b, a) in self.controller.link_ports
        )

    def port(self, a, b):

        if not self.is_up(a, b):
            return None

        return self.controller.link_ports.get((a, b))

    def neighbors(self, sw):

        return sorted(
            nb for nb in self.controller.graph.get(sw, {})
            if self.is_up(sw, nb)
        )

    def link_of_port(self, sw, port):

        for (a, b), p in self.controller.link_ports.items():

            if a == sw and p == port:
                return b

        return None

    def set_link_state(self, a, b, up):

        link = frozenset((a, b))

        if up:
            self._down.discard(link)
        else:
            self._down.add(link)

    def default_path(self, src, dst, key=None):

        return self.controller.select_path(
            src, dst, key
        )


# ==========================================
# INTEGRATED CAMPUS CONTROLLER
# ==========================================

class CampusController(discovery.Discovery):

    def __init__(self, *args, **kwargs):

        self.load_policy = None
        self.installer = None
        self.view = None
        self.startup_complete = False

        super().__init__(*args, **kwargs)

        # Select hop, ecmp or load policy
        self.policy = os.environ.get(
            "ROUTING_POLICY", "hop"
        ).lower()

        if self.policy not in ("hop", "ecmp", "load"):
            raise ValueError("Invalid routing policy")

        self.load_policy = LoadPolicy(self)

        self.view = DynamicTopologyView(self)

        self.installer = FlowInstaller(
            view=self.view,
            path_fn=self.select_path,
            log=self.logger.info,
            policy=self.policy
        )

        self.load_policy.start()
        self.state_thread = hub.spawn(self.export_state_loop)

        self.logger.info(
            "INTEGRATED CONTROLLER STARTED | Policy=%s",
            self.policy
        )

    # ==========================================
    # F3: INITIAL TOPOLOGY STABILIZATION
    # ==========================================

    def topology_is_stable(self):

        elapsed = (
            time.monotonic()
            - self.last_topology_change
        )

        if elapsed < self.STABILIZATION_TIME:
            return False

        if not self.startup_complete:

            if len(self.datapaths) != 6:
                return False

            if len(self.link_ports) != 18:
                return False

            self.startup_complete = True

        self.host_learning_ready = True

        return True

    # ==========================================
    # F4 + F6: PATH SELECTION
    # ==========================================

    def select_path(self, src, dst, key=None):

        with self.lock:

            graph = self.load_policy.weighted_graph(
                self.policy
            )

            # Only use operational bidirectional links
            graph = {
                a: {
                    b: weight
                    for b, weight in neighbors.items()
                    if self.view.is_up(a, b)
                }
                for a, neighbors in graph.items()
                if int(a[1:]) in self.datapaths
            }

            if src not in graph or dst not in graph:
                return None

            path = compute_path(
                graph,
                src,
                dst,
                policy=self.policy,
                flow=key
            )

            self.logger.info(
                "PATH SELECTED | Policy=%s | Path=%s",
                self.policy,
                path
            )

            return path

    # ==========================================
    # F5: DATAPATH REGISTRATION
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPStateChange,
        [MAIN_DISPATCHER, DEAD_DISPATCHER]
    )
    def switch_state_handler(self, ev):

        with self.lock:

            super().switch_state_handler(ev)

            if self.installer is None:
                return

            dp = ev.datapath

            if ev.state == MAIN_DISPATCHER:

                self.installer.register_dp(dp)

            elif ev.state == DEAD_DISPATCHER:

                self.installer.unregister_dp(dp)

                sw = f"s{dp.id}"

                for flow in list(
                    self.installer.flows.values()
                ):

                    if sw in flow.path:

                        self.installer.remove_flow(
                            flow,
                            "switch disconnected"
                        )

    # ==========================================
    # F2 + F3 + F5: PACKET DISPATCH
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPPacketIn,
        MAIN_DISPATCHER
    )
    def packet_in_handler(self, ev):

        with self.lock:

            before_links = set(self.link_ports)

            # Process topology discovery and host learning
            super().packet_in_handler(ev)

            if self.installer is None:
                return

            # Detect links restored through LLDP
            after_links = set(self.link_ports)

            for a, b in after_links - before_links:

                if (
                    (b, a) in after_links
                    and (b, a) in before_links
                ):

                    self.view.set_link_state(a, b, True)

                    self.installer.log(
                        "LINK_AVAILABLE",
                        link=f"{a}-{b}"
                    )

            msg = ev.msg
            pkt = packet.Packet(msg.data)

            # ARP and LLDP already handled by F2/F3
            if pkt.get_protocol(ipv4.ipv4) is None:
                return

            key = self.installer._parse(msg)

            if key is None:
                return

            known = key in self.installer.by_key

            # New flows must originate at host-facing ports
            if not known:

                if not self.topology_is_stable():
                    return

                if not self.is_host_port(
                    msg.datapath,
                    msg.match["in_port"]
                ):
                    return

            before = set(self.installer.flows)

            self.installer.handle_packet_in(ev)

            # F6: reserve utilization for newly installed flows
            if self.policy == "load":

                new_flows = (
                    set(self.installer.flows) - before
                )

                for fid in new_flows:

                    flow = self.installer.flows[fid]

                    self.load_policy.reserve_path(
                        flow.path
                    )

    # ==========================================
    # F5: EXPIRED FLOW CLEANUP
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPFlowRemoved,
        MAIN_DISPATCHER
    )
    def flow_removed_handler(self, ev):

        with self.lock:

            if self.installer is not None:

                self.installer.handle_flow_removed(ev)

    # ==========================================
    # F6: PORT STATISTICS
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPPortStatsReply,
        MAIN_DISPATCHER
    )
    def port_stats_reply_handler(self, ev):

        if self.load_policy is None:
            return

        self.load_policy.handle_port_stats(ev.msg)

        sw = f"s{ev.msg.datapath.id}"

        for link in self.load_policy.export_utilization():

            if link["src"] == sw:

                self.logger.debug(
                    "LINK UTIL: %s | %.2f%% | Weight=%.4f",
                    link["link"],
                    link["util"] * 100,
                    link["weight"]
                )

    # ==========================================
    # F2 + F6 + F7: LINK FAILURE RECOVERY
    # ==========================================

    def remove_link(self, src, dst, reason):

        with self.lock:

            existed = (
                (src, dst) in self.link_ports
                or (dst, src) in self.link_ports
            )

            super().remove_link(src, dst, reason)

            if self.load_policy is not None:

                self.load_policy.clear_link(src, dst)

            if not existed or self.installer is None:
                return

            t0 = time.time()

            self.installer.log(
                "LINK_DOWN",
                link=f"{src}-{dst}",
                source=reason
            )

            affected = [
                flow
                for flow in list(
                    self.installer.flows.values()
                )
                if self.installer._uses_link(
                    flow, src, dst
                )
            ]

            for flow in affected:

                src_host = self.view.host(flow.key[0])
                dst_host = self.view.host(flow.key[1])

                if src_host is None or dst_host is None:

                    self.installer.remove_flow(
                        flow,
                        "host unavailable"
                    )

                    continue

                # Reuse Wajid's recovery implementation
                self.installer._recover(flow)

                if (
                    self.policy == "load"
                    and flow.id in self.installer.flows
                ):

                    self.load_policy.reserve_path(
                        flow.path
                    )

            self.installer.log(
                "RECOVERY_DONE",
                link=f"{src}-{dst}",
                flows=len(affected),
                ms=int((time.time() - t0) * 1000)
            )


    # ==========================================
    # LIVE STATE EXPORT FOR API AND EXPERIMENTS
    # ==========================================

    def export_state_loop(self):

        filename = os.environ.get(
            "SDN_STATE_FILE",
            "/tmp/sdn_state.json"
        )

        while True:

            try:

                with self.lock:

                    switches = [
                        {"id": f"s{dpid}"}
                        for dpid in sorted(self.datapaths)
                    ]

                    flows = [
                        {
                            "id": f.id,
                            "src_host": self.view.host_name(f.key[0]),
                            "dst_host": self.view.host_name(f.key[1]),
                            "src_ip": f.key[0],
                            "dst_ip": f.key[1],
                            "proto": f.key[2],
                            "src_port": f.key[3],
                            "dst_port": f.key[4],
                            "path": list(f.path),
                            "policy": self.policy
                        }
                        for f in self.installer.flows.values()
                    ]

                    state = {
                        "timestamp": time.time(),
                        "policy": self.policy,
                        "switches": switches,
                        "links": [
                            dict(link, state="up")
                            for link in self.load_policy.export_utilization()
                        ],
                        "hosts": dict(self.hosts),
                        "flows": flows,
                        "events": list(self.installer.events),
                        "stats": dict(self.installer.stats)
                    }

                temporary = filename + ".tmp"

                with open(temporary, "w") as fh:
                    json.dump(state, fh, indent=2)

                os.replace(temporary, filename)

            except Exception:

                self.logger.exception(
                    "State export failed"
                )

            hub.sleep(0.5)
