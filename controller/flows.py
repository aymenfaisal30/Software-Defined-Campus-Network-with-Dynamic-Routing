#!/usr/bin/env python3
"""
F5 - Flow-rule installer and flow bookkeeping (EE-347, Group 7)

On a table miss for an IPv4 flow (TCP / UDP / ICMP):
  1. compute a path (own hop-count default, or an injected path_fn)
  2. install forward AND reverse rules on every switch of the path
     (match: IPv4 src/dst + proto + L4 ports for TCP/UDP; no ports for ICMP;
      cookie = flow id, idle timeout 10 s, SEND_FLOW_REM flag set)
  3. release the first packet with Packet-Out
On the first Flow-Removed of a flow, delete the flow's remaining rules by
cookie and drop it from the flow-to-path table.

F7/F8 (failure recovery / restoration) will be added to this same file.

Standalone test (needs Ryu venv, run from repo root):
    ryu-manager controller/flows.py
Plug-in points for the team:
    FlowInstaller(path_fn=...)       path_fn(src_sw, dst_sw, key) -> ["s5","s3","s1"] or None
    installer.view.set_link_state()  discovery tells us a link went down / up
    installer.view.hosts             host table: ip -> (name, mac, switch, port)
"""
import json
import os
import time
from collections import deque

from ryu.base import app_manager
from ryu.lib import hub
from ryu.controller import ofp_event
from ryu.controller.handler import (CONFIG_DISPATCHER, MAIN_DISPATCHER,
                                    DEAD_DISPATCHER, set_ev_cls)
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, ipv4, tcp, udp, arp, ether_types

# ------------------------------------------------ static topology (stand-in)
# Keep in sync with topology/campus_topo.py. Port numbers follow the order in
# which Mininet adds the links (inter-switch links first, then hosts).
ACCESS = {"s5", "s6"}                      # never used as transit
_LINKS = [("s1", "s2"), ("s3", "s1"), ("s3", "s2"), ("s4", "s1"), ("s4", "s2"),
          ("s5", "s3"), ("s5", "s4"), ("s6", "s3"), ("s6", "s4")]
_HOSTS = [("h1", "10.0.0.1", "s5"), ("h2", "10.0.0.2", "s5"),
          ("h3", "10.0.0.3", "s6"), ("h4", "10.0.0.4", "s6"),
          ("srv1", "10.0.0.5", "s1"), ("srv2", "10.0.0.6", "s2")]


def _snum(sw):
    return int(sw[1:])


class TopologyView(object):
    """Switch graph + port numbers + host locations + link up/down state."""

    def __init__(self):
        self._port = {}          # (a, b) -> port on a that leads to b
        self._down = set()       # frozenset({a, b}) for links that are down
        self._adj = {}
        count = {}

        def next_port(sw):
            count[sw] = count.get(sw, 0) + 1
            return count[sw]

        for a, b in _LINKS:
            self._port[(a, b)] = next_port(a)
            self._port[(b, a)] = next_port(b)
            self._adj.setdefault(a, set()).add(b)
            self._adj.setdefault(b, set()).add(a)

        self.hosts = {}          # ip -> (name, mac, switch, port)
        for i, (name, ip, sw) in enumerate(_HOSTS):
            mac = "00:00:00:00:00:%02x" % (i + 1)
            self.hosts[ip] = (name, mac, sw, next_port(sw))

    # --- link state (used by F7 / F8 and by discovery later)
    def set_link_state(self, a, b, up):
        key = frozenset((a, b))
        if up:
            self._down.discard(key)
        else:
            self._down.add(key)

    def is_up(self, a, b):
        return frozenset((a, b)) not in self._down

    def has_link(self, a, b):
        return (a, b) in self._port

    def link_of_port(self, sw, port):
        """Neighbour switch behind this port (None for host-facing ports)."""
        for (a, b), p in self._port.items():
            if a == sw and p == port:
                return b
        return None

    # --- lookups
    def port(self, a, b):
        """Port on switch a that leads to switch b (None if no link / down)."""
        if (a, b) not in self._port or not self.is_up(a, b):
            return None
        return self._port[(a, b)]

    def neighbors(self, sw):
        return sorted((n for n in self._adj.get(sw, ()) if self.is_up(sw, n)),
                      key=_snum)

    def host(self, ip):
        return self.hosts.get(ip)

    def host_name(self, ip):
        h = self.hosts.get(ip)
        return h[0] if h else ip

    # --- default path: hop count, ties -> lowest switch id, no access transit
    def default_path(self, src_sw, dst_sw, key=None):
        if src_sw == dst_sw:
            return [src_sw]
        prev = {src_sw: None}
        queue = deque([src_sw])
        while queue:
            cur = queue.popleft()
            if cur == dst_sw:
                break
            if cur in ACCESS and cur != src_sw:
                continue
            for nb in self.neighbors(cur):
                if nb not in prev:
                    prev[nb] = cur
                    queue.append(nb)
        if dst_sw not in prev:
            return None
        path, node = [], dst_sw
        while node is not None:
            path.append(node)
            node = prev[node]
        return path[::-1]


# ------------------------------------------------------------ flow bookkeeping
class Flow(object):
    def __init__(self, fid, cookie, key, path, fwd_out, rev_out):
        self.id = fid                  # stable id shown to the user / REST API
        self.cookie = cookie           # cookie currently on the switches
        self.key = key                 # forward 5-tuple (src, dst, proto, sport, dport)
        self.path = path               # ["s5", "s3", "s1"]
        self.fwd_out = fwd_out         # switch -> output port (forward direction)
        self.rev_out = rev_out         # switch -> output port (reverse direction)
        self.created = time.time()

    @property
    def rev_key(self):
        s, d, p, sp, dp = self.key
        return (d, s, p, dp, sp)


class FlowInstaller(object):
    IDLE_TIMEOUT = 10
    PRIORITY = 10

    def __init__(self, view=None, path_fn=None, log=None, policy="hop"):
        self.view = view or TopologyView()
        self.path_fn = path_fn or self.view.default_path
        self.policy = policy
        self._log_fn = log or print
        self.dps = {}                  # "s1" -> datapath
        self.flows = {}                # flow id -> Flow
        self.by_cookie = {}            # cookie  -> Flow
        self.by_key = {}               # 5-tuple (either direction) -> (Flow, is_forward)
        self._counter = 0
        self.events = []               # controller timeline (used for T3)
        self.stats = {"packet_in": 0, "packet_out": 0,
                      "flow_mod": 0, "flow_removed": 0}

    # --- small helpers
    def log(self, event, **kw):
        now = time.time()
        extra = " ".join("%s=%s" % (k, v) for k, v in kw.items())
        self.events.append(dict(kw, t=now, event=event))
        self._log_fn("t=%.3f %s %s" % (now, event, extra))

    def alloc_id(self):
        """Ids and cookies come from one counter, so they never collide."""
        self._counter += 1
        return self._counter

    def register_dp(self, dp):
        self.dps["s%d" % dp.id] = dp

    def unregister_dp(self, dp):
        if self.dps.get("s%d" % dp.id) is dp:
            del self.dps["s%d" % dp.id]

    # --- OpenFlow message builders
    @staticmethod
    def _match(parser, key):
        src, dst, proto, sport, dport = key
        kw = dict(eth_type=ether_types.ETH_TYPE_IP, ipv4_src=src,
                  ipv4_dst=dst, ip_proto=proto)
        if proto == 6:
            kw.update(tcp_src=sport, tcp_dst=dport)
        elif proto == 17:
            kw.update(udp_src=sport, udp_dst=dport)
        return parser.OFPMatch(**kw)

    def _add_rule(self, dp, key, out_port, cookie):
        ofp, parser = dp.ofproto, dp.ofproto_parser
        actions = [parser.OFPActionOutput(out_port)]
        inst = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)]
        dp.send_msg(parser.OFPFlowMod(
            datapath=dp, cookie=cookie, cookie_mask=0, table_id=0,
            command=ofp.OFPFC_ADD, idle_timeout=self.IDLE_TIMEOUT,
            hard_timeout=0, priority=self.PRIORITY,
            buffer_id=ofp.OFP_NO_BUFFER, out_port=ofp.OFPP_ANY,
            out_group=ofp.OFPG_ANY, flags=ofp.OFPFF_SEND_FLOW_REM,
            match=self._match(parser, key), instructions=inst))
        self.stats["flow_mod"] += 1

    def delete_cookie(self, dp, cookie):
        """Delete every rule on this switch that carries this cookie."""
        ofp, parser = dp.ofproto, dp.ofproto_parser
        dp.send_msg(parser.OFPFlowMod(
            datapath=dp, cookie=cookie, cookie_mask=0xFFFFFFFFFFFFFFFF,
            table_id=ofp.OFPTT_ALL, command=ofp.OFPFC_DELETE,
            out_port=ofp.OFPP_ANY, out_group=ofp.OFPG_ANY,
            match=parser.OFPMatch()))
        self.stats["flow_mod"] += 1

    def _packet_out(self, dp, msg, in_port, out_port):
        ofp, parser = dp.ofproto, dp.ofproto_parser
        data = msg.data if msg.buffer_id == ofp.OFP_NO_BUFFER else None
        dp.send_msg(parser.OFPPacketOut(
            datapath=dp, buffer_id=msg.buffer_id, in_port=in_port,
            actions=[parser.OFPActionOutput(out_port)], data=data))
        self.stats["packet_out"] += 1

    # --- packet parsing
    @staticmethod
    def _parse(msg):
        pkt = packet.Packet(msg.data)
        ip4 = pkt.get_protocol(ipv4.ipv4)
        if ip4 is None:
            return None
        sport = dport = 0
        if ip4.proto == 6:
            t = pkt.get_protocol(tcp.tcp)
            if t is None:
                return None
            sport, dport = t.src_port, t.dst_port
        elif ip4.proto == 17:
            u = pkt.get_protocol(udp.udp)
            if u is None:
                return None
            sport, dport = u.src_port, u.dst_port
        elif ip4.proto != 1:           # only TCP, UDP, ICMP are handled
            return None
        return (ip4.src, ip4.dst, ip4.proto, sport, dport)

    # --- F5: table miss -> path -> rules -> Packet-Out
    def handle_packet_in(self, ev):
        """Returns True if the packet was an IPv4 flow packet we dealt with."""
        msg = ev.msg
        dp = msg.datapath
        in_sw = "s%d" % dp.id
        in_port = msg.match["in_port"]
        key = self._parse(msg)
        if key is None:
            return False
        self.stats["packet_in"] += 1

        # a packet of a flow we already know (race / late Packet-In)
        known = self.by_key.get(key)
        if known:
            flow, forward = known
            out = (flow.fwd_out if forward else flow.rev_out).get(in_sw)
            if out is not None:
                self._packet_out(dp, msg, in_port, out)
            return True

        src_h, dst_h = self.view.host(key[0]), self.view.host(key[1])
        if src_h is None or dst_h is None:
            self.log("DROP_UNKNOWN_HOST", src=key[0], dst=key[1])
            return True
        src_sw, src_port = src_h[2], src_h[3]
        dst_sw, dst_port = dst_h[2], dst_h[3]

        path = self.path_fn(src_sw, dst_sw, key)
        if not path:
            self.log("NO_PATH", src=key[0], dst=key[1])
            return True

        fwd_out, rev_out = {}, {}
        for i, sw in enumerate(path):
            fwd_out[sw] = dst_port if i == len(path) - 1 else self.view.port(sw, path[i + 1])
            rev_out[sw] = src_port if i == 0 else self.view.port(sw, path[i - 1])
        if None in fwd_out.values() or None in rev_out.values():
            self.log("PATH_HAS_DOWN_LINK", path="-".join(path))
            return True

        fid = self.alloc_id()
        flow = Flow(fid, fid, key, path, fwd_out, rev_out)     # cookie = flow id
        rev_key = flow.rev_key

        # install egress -> ingress so the first packet never outruns the rules
        for sw in reversed(path):
            sw_dp = self.dps.get(sw)
            if sw_dp is None:
                continue
            self._add_rule(sw_dp, key, fwd_out[sw], flow.cookie)
            self._add_rule(sw_dp, rev_key, rev_out[sw], flow.cookie)

        self.flows[fid] = flow
        self.by_cookie[flow.cookie] = flow
        self.by_key[key] = (flow, True)
        self.by_key[rev_key] = (flow, False)

        out = fwd_out.get(in_sw)
        if out is not None:
            self._packet_out(dp, msg, in_port, out)
        self.log("FLOW_INSTALLED", id=fid,
                 flow="%s>%s/%d" % (self.view.host_name(key[0]),
                                    self.view.host_name(key[1]), key[2]),
                 path="-".join(path))
        return True

    # --- F5: Flow-Removed -> delete the rest of the flow by cookie
    def handle_flow_removed(self, ev):
        msg = ev.msg
        self.stats["flow_removed"] += 1
        flow = self.by_cookie.get(msg.cookie)
        if flow is None:               # already cleaned up by an earlier message
            return
        self.remove_flow(flow, "flow_removed from s%d" % msg.datapath.id)

    def remove_flow(self, flow, reason):
        for sw in flow.path:
            sw_dp = self.dps.get(sw)
            if sw_dp is not None:
                self.delete_cookie(sw_dp, flow.cookie)
        self.by_cookie.pop(flow.cookie, None)
        self.by_key.pop(flow.key, None)
        self.by_key.pop(flow.rev_key, None)
        self.flows.pop(flow.id, None)
        self.log("FLOW_REMOVED", id=flow.id, reason=reason)

    # --- F7: link-failure recovery
    @staticmethod
    def _uses_link(flow, a, b):
        pair = {a, b}
        return any({flow.path[i], flow.path[i + 1]} == pair
                   for i in range(len(flow.path) - 1))

    def _build_hops(self, path, src_port, dst_port):
        """Output port per switch, both directions. (None, None) if a link is down."""
        fwd_out, rev_out = {}, {}
        for i, sw in enumerate(path):
            fwd_out[sw] = dst_port if i == len(path) - 1 else self.view.port(sw, path[i + 1])
            rev_out[sw] = src_port if i == 0 else self.view.port(sw, path[i - 1])
        if None in fwd_out.values() or None in rev_out.values():
            return None, None
        return fwd_out, rev_out

    def handle_port_status(self, ev):
        """Port-Status from a switch: an inter-switch port going down = link down."""
        msg = ev.msg
        dp = msg.datapath
        ofp = dp.ofproto
        if msg.reason != ofp.OFPPR_MODIFY:
            return
        sw = "s%d" % dp.id
        nb = self.view.link_of_port(sw, msg.desc.port_no)
        if nb is None:                 # host-facing port: not a link
            return
        down = bool(msg.desc.state & ofp.OFPPS_LINK_DOWN) or \
            bool(msg.desc.config & ofp.OFPPC_PORT_DOWN)
        self.log("PORT_STATUS", sw=sw, port=msg.desc.port_no, down=down)
        if down:
            self.link_down(sw, nb)
        else:
            self.link_up(sw, nb)

    def link_down(self, a, b, source="port-status"):
        """Remove the link from the graph and repair every flow that used it."""
        if not self.view.has_link(a, b) or not self.view.is_up(a, b):
            return                     # unknown link, or the other end already reported it
        t0 = time.time()
        self.view.set_link_state(a, b, False)
        self.log("LINK_DOWN", link="%s-%s" % (a, b), source=source)
        affected = [f for f in list(self.flows.values()) if self._uses_link(f, a, b)]
        for flow in affected:
            self._recover(flow)
        self.log("RECOVERY_DONE", link="%s-%s" % (a, b), flows=len(affected),
                 ms=int((time.time() - t0) * 1000))

    def link_up(self, a, b, source="port-status"):
        """F8: re-add a restored link. New flows may use it; existing flows stay put."""
        if not self.view.has_link(a, b) or self.view.is_up(a, b):
            return                     # unknown link, or the other end already reported it
        self.view.set_link_state(a, b, True)
        self.log("LINK_UP", link="%s-%s" % (a, b), source=source)
        self.log("LINK_RESTORED", link="%s-%s" % (a, b),
                 flows_kept=len(self.flows),
                 note="existing flows keep their current paths")

    def _recover(self, flow):
        """Make-before-break: new path with a fresh cookie, then delete the old rules."""
        src_h, dst_h = self.view.host(flow.key[0]), self.view.host(flow.key[1])
        path = self.path_fn(src_h[2], dst_h[2], flow.key)
        fwd_out = rev_out = None
        if path:
            fwd_out, rev_out = self._build_hops(path, src_h[3], dst_h[3])
        if not path or fwd_out is None:
            self.log("FLOW_NO_PATH", id=flow.id)
            self.remove_flow(flow, "no path after link failure")
            return
        self.log("PATH_RECOMPUTED", id=flow.id, new="-".join(path))

        old_cookie, old_path = flow.cookie, list(flow.path)
        new_cookie = self.alloc_id()
        rev_key = flow.rev_key
        for sw in reversed(path):      # egress -> ingress: one-step switch-over
            sw_dp = self.dps.get(sw)
            if sw_dp is None:
                continue
            self._add_rule(sw_dp, flow.key, fwd_out[sw], new_cookie)
            self._add_rule(sw_dp, rev_key, rev_out[sw], new_cookie)
        self.log("RULES_INSTALLED", id=flow.id, cookie=new_cookie)

        self.by_cookie.pop(old_cookie, None)
        flow.cookie, flow.path = new_cookie, path
        flow.fwd_out, flow.rev_out = fwd_out, rev_out
        self.by_cookie[new_cookie] = flow

        for sw in old_path:            # rules overwritten above carry the new cookie and stay
            sw_dp = self.dps.get(sw)
            if sw_dp is not None:
                self.delete_cookie(sw_dp, old_cookie)
        self.log("FLOW_REROUTED", id=flow.id, old="-".join(old_path),
                 new="-".join(path))

    # --- for F9 (same format as data/sample/network_state.json "flows")
    def export_flows(self):
        return [{"id": f.id,
                 "src_host": self.view.host_name(f.key[0]),
                 "dst_host": self.view.host_name(f.key[1]),
                 "path": list(f.path),
                 "policy": self.policy}
                for f in self.flows.values()]


# ------------------------------------------------------ standalone Ryu app
class FlowApp(app_manager.RyuApp):
    """Minimal app so F5 can run alone: ryu-manager controller/flows.py"""
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.installer = FlowInstaller(log=self.logger.info)
        hub.spawn(self._dump_state)

    def _dump_state(self):
        """Write controller state to a JSON file every 0.5 s (read by tools/harness.py)."""
        path = os.environ.get("SDN_STATE_FILE", "/tmp/sdn_state.json")
        while True:
            try:
                inst = self.installer
                flows = [{"id": f.id,
                          "src_host": inst.view.host_name(f.key[0]),
                          "dst_host": inst.view.host_name(f.key[1]),
                          "proto": f.key[2], "sport": f.key[3], "dport": f.key[4],
                          "path": list(f.path), "policy": inst.policy}
                         for f in list(inst.flows.values())]
                tmp = path + ".tmp"
                with open(tmp, "w") as fh:
                    json.dump({"flows": flows, "events": list(inst.events),
                               "stats": dict(inst.stats)}, fh)
                os.replace(tmp, path)
            except Exception as exc:
                self.logger.warning("state dump failed: %s", exc)
            hub.sleep(0.5)

    @set_ev_cls(ofp_event.EventOFPStateChange, [MAIN_DISPATCHER, DEAD_DISPATCHER])
    def _state_change(self, ev):
        if ev.datapath is None:
            return
        if ev.state == MAIN_DISPATCHER:
            self.installer.register_dp(ev.datapath)
        else:
            self.installer.unregister_dp(ev.datapath)

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def _features(self, ev):
        dp = ev.msg.datapath
        ofp, parser = dp.ofproto, dp.ofproto_parser
        actions = [parser.OFPActionOutput(ofp.OFPP_CONTROLLER,
                                          ofp.OFPCML_NO_BUFFER)]
        inst = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)]
        dp.send_msg(parser.OFPFlowMod(datapath=dp, priority=0,
                                      match=parser.OFPMatch(),
                                      instructions=inst))        # table-miss

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def _packet_in(self, ev):
        msg = ev.msg
        pkt = packet.Packet(msg.data)
        a = pkt.get_protocol(arp.arp)
        if a is not None:
            self._temp_arp(msg, pkt, a)      # TEMP stand-in for F3 (Minahil)
            return
        self.installer.handle_packet_in(ev)

    @set_ev_cls(ofp_event.EventOFPPortStatus, MAIN_DISPATCHER)
    def _port_status(self, ev):
        self.installer.handle_port_status(ev)

    @set_ev_cls(ofp_event.EventOFPFlowRemoved, MAIN_DISPATCHER)
    def _flow_removed(self, ev):
        self.installer.handle_flow_removed(ev)

    def _temp_arp(self, msg, pkt, a):
        """Answer ARP requests from the static host table (replaced by F3)."""
        if a.opcode != arp.ARP_REQUEST:
            return
        target = self.installer.view.host(a.dst_ip)
        if target is None:
            return
        mac = target[1]
        eth = pkt.get_protocol(ethernet.ethernet)
        dp = msg.datapath
        ofp, parser = dp.ofproto, dp.ofproto_parser
        reply = packet.Packet()
        reply.add_protocol(ethernet.ethernet(ethertype=eth.ethertype,
                                             dst=eth.src, src=mac))
        reply.add_protocol(arp.arp(opcode=arp.ARP_REPLY, src_mac=mac,
                                   src_ip=a.dst_ip, dst_mac=a.src_mac,
                                   dst_ip=a.src_ip))
        reply.serialize()
        dp.send_msg(parser.OFPPacketOut(
            datapath=dp, buffer_id=ofp.OFP_NO_BUFFER,
            in_port=ofp.OFPP_CONTROLLER,
            actions=[parser.OFPActionOutput(msg.match["in_port"])],
            data=reply.data))
