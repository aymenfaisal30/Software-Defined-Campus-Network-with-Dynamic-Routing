
from os_ken.base import app_manager
from os_ken.controller import ofp_event
from os_ken.controller.handler import (
    CONFIG_DISPATCHER,
    MAIN_DISPATCHER,
    DEAD_DISPATCHER,
    set_ev_cls
)
from os_ken.ofproto import ofproto_v1_3
from os_ken.lib.packet import packet
from os_ken.lib.packet import ethernet
from os_ken.lib.packet import lldp
from os_ken.lib.packet import ether_types
from os_ken.lib import hub

import struct
import time
import threading


class Discovery(app_manager.OSKenApp):

    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    PROBE_INTERVAL = 2
    LINK_TIMEOUT = 15

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.datapaths = {}
        self.graph = {}
        self.link_ports = {}
        self.last_seen = {}
        self.link_endpoints = {}
        self.lock = threading.RLock()

        self.logger.info("Discovery module started")

        self.probe_thread = hub.spawn(self.probe_loop)

    # ==========================================
    # F2: SWITCH REGISTRATION
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPStateChange,
        [MAIN_DISPATCHER, DEAD_DISPATCHER]
    )
    def switch_state_handler(self, ev):

        dp = ev.datapath
        dpid = dp.id
        switch_name = f"s{dpid}"

        with self.lock:

            if ev.state == MAIN_DISPATCHER:

                self.datapaths[dpid] = dp
                self.graph.setdefault(switch_name, {})

                self.logger.info(
                    "Switch connected: %s", switch_name
                )

            elif ev.state == DEAD_DISPATCHER:

                if self.datapaths.get(dpid) is not dp:
                    return

                self.datapaths.pop(dpid, None)

                for src, dst in list(self.link_ports):
                    if switch_name in (src, dst):
                        self.remove_link(
                            src, dst, "Switch disconnected"
                        )

                self.graph.pop(switch_name, None)

                self.logger.info(
                    "Switch disconnected: %s",
                    switch_name
                )

    # ==========================================
    # F2: LLDP FLOW RULE
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPSwitchFeatures,
        CONFIG_DISPATCHER
    )
    def switch_features_handler(self, ev):

        dp = ev.msg.datapath
        ofp = dp.ofproto
        parser = dp.ofproto_parser

        match = parser.OFPMatch(
            eth_type=ether_types.ETH_TYPE_LLDP
        )

        actions = [
            parser.OFPActionOutput(
                ofp.OFPP_CONTROLLER,
                ofp.OFPCML_NO_BUFFER
            )
        ]

        instructions = [
            parser.OFPInstructionActions(
                ofp.OFPIT_APPLY_ACTIONS,
                actions
            )
        ]

        dp.send_msg(
            parser.OFPFlowMod(
                datapath=dp,
                priority=100,
                match=match,
                instructions=instructions
            )
        )

    # ==========================================
    # F2: LLDP PACKET GENERATION
    # ==========================================

    def create_lldp_packet(self, dpid, port_no, src_mac):

        pkt = packet.Packet()

        pkt.add_protocol(
            ethernet.ethernet(
                dst="01:80:c2:00:00:0e",
                src=src_mac,
                ethertype=ether_types.ETH_TYPE_LLDP
            )
        )

        pkt.add_protocol(
            lldp.lldp([
                lldp.ChassisID(
                    subtype=lldp.ChassisID.SUB_LOCALLY_ASSIGNED,
                    chassis_id=str(dpid).encode()
                ),

                lldp.PortID(
                    subtype=lldp.PortID.SUB_PORT_COMPONENT,
                    port_id=struct.pack("!I", port_no)
                ),

                lldp.TTL(ttl=6),

                lldp.End()
            ])
        )

        pkt.serialize()

        return pkt.data

    # ==========================================
    # F2: CHECK PORT STATE
    # ==========================================

    def port_is_up(self, dp, port):

        ofp = dp.ofproto

        if port.port_no >= ofp.OFPP_MAX:
            return False

        if port.state & ofp.OFPPS_LINK_DOWN:
            return False

        if port.config & ofp.OFPPC_PORT_DOWN:
            return False

        return True

    # ==========================================
    # F2: SEND LLDP PROBE
    # ==========================================

    def send_lldp(self, dp, port):

        ofp = dp.ofproto
        parser = dp.ofproto_parser

        data = self.create_lldp_packet(
            dp.id,
            port.port_no,
            port.hw_addr
        )

        actions = [
            parser.OFPActionOutput(port.port_no)
        ]

        dp.send_msg(
            parser.OFPPacketOut(
                datapath=dp,
                buffer_id=ofp.OFP_NO_BUFFER,
                in_port=ofp.OFPP_CONTROLLER,
                actions=actions,
                data=data
            )
        )

    # ==========================================
    # F2: PERIODIC PROBE TRANSMISSION
    # ==========================================

    def probe_loop(self):

        while self.is_active:

            with self.lock:
                datapaths = list(self.datapaths.values())

            for dp in datapaths:

                for port in list(dp.ports.values()):

                    if self.port_is_up(dp, port):
                        self.send_lldp(dp, port)

            self.check_link_timeouts()

            hub.sleep(self.PROBE_INTERVAL)

    # ==========================================
    # F2: RECEIVE LLDP AND DISCOVER LINKS
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPPacketIn,
        MAIN_DISPATCHER
    )
    def packet_in_handler(self, ev):

        msg = ev.msg
        dp = msg.datapath

        pkt = packet.Packet(msg.data)
        lldp_data = pkt.get_protocol(lldp.lldp)

        if lldp_data is None:
            return

        try:

            src_dpid = int(
                lldp_data.tlvs[0].chassis_id.decode()
            )

            src_port = struct.unpack(
                "!I",
                lldp_data.tlvs[1].port_id
            )[0]

        except (
            ValueError,
            AttributeError,
            IndexError,
            struct.error
        ):
            return

        dst_dpid = dp.id
        dst_port = msg.match["in_port"]

        if src_dpid == dst_dpid:
            return

        with self.lock:

            src_dp = self.datapaths.get(src_dpid)

            if src_dp is None:
                return

            if self.datapaths.get(dst_dpid) is not dp:
                return

            source_port = src_dp.ports.get(src_port)
            destination_port = dp.ports.get(dst_port)

            if source_port is None or destination_port is None:
                return

            if not self.port_is_up(src_dp, source_port):
                return

            if not self.port_is_up(dp, destination_port):
                return

            src_sw = f"s{src_dpid}"
            dst_sw = f"s{dst_dpid}"

            link = (src_sw, dst_sw)

            new_link = link not in self.link_ports

            self.graph.setdefault(src_sw, {})
            self.graph.setdefault(dst_sw, {})

            self.graph[src_sw][dst_sw] = 1

            self.link_ports[link] = src_port

            self.link_endpoints[link] = (
                src_port, dst_port
            )

            self.last_seen[link] = time.monotonic()

            if new_link:

                self.logger.info(
                    "Link discovered: %s:%s -> %s:%s",
                    src_sw,
                    src_port,
                    dst_sw,
                    dst_port
                )

                self.logger.info(
                    "Current topology: %s", self.graph
                )

    # ==========================================
    # F2: REMOVE FAILED LINK
    # ==========================================

    def remove_link(self, src, dst, reason):

        with self.lock:

            removed = False

            # Remove both directions of the physical link
            for a, b in [(src, dst), (dst, src)]:

                if (a, b) in self.link_ports:
                    removed = True

                self.link_ports.pop((a, b), None)
                self.link_endpoints.pop((a, b), None)
                self.last_seen.pop((a, b), None)

                if a in self.graph:
                    self.graph[a].pop(b, None)

            if removed:

                self.logger.info(
                    "LINK DOWN: %s <-> %s | Reason: %s",
                    src,
                    dst,
                    reason
                )

                self.logger.info(
                    "Current topology: %s", self.graph
                )

    # ==========================================
    # F2: LLDP TIMEOUT DETECTION
    # ==========================================

    def check_link_timeouts(self):

        now = time.monotonic()

        with self.lock:

            for link, last_time in list(self.last_seen.items()):

                if link not in self.last_seen:
                    continue

                if now - last_time >= self.LINK_TIMEOUT:

                    src, dst = link

                    self.remove_link(
                        src,
                        dst,
                        "LLDP timeout"
                    )

    # ==========================================
    # F2: PORT STATUS / FAILURE DETECTION
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPPortStatus,
        MAIN_DISPATCHER
    )
    def port_status_handler(self, ev):

        msg = ev.msg
        dp = msg.datapath
        ofp = dp.ofproto

        port = msg.desc
        port_no = port.port_no

        switch_name = f"s{dp.id}"

        port_down = (
            msg.reason == ofp.OFPPR_DELETE
            or bool(port.state & ofp.OFPPS_LINK_DOWN)
            or bool(port.config & ofp.OFPPC_PORT_DOWN)
        )

        with self.lock:

            if port_down:

                self.logger.info(
                    "Port down: %s:%s",
                    switch_name,
                    port_no
                )

                for link, endpoints in list(
                    self.link_endpoints.items()
                ):

                    src, dst = link
                    src_port, dst_port = endpoints

                    affected = (
                        (src == switch_name and
                         src_port == port_no)
                        or
                        (dst == switch_name and
                         dst_port == port_no)
                    )

                    if affected:

                        self.remove_link(
                            src,
                            dst,
                            "Port-Status event"
                        )

            else:

                self.logger.info(
                    "Port operational: %s:%s "
                    "- awaiting LLDP confirmation",
                    switch_name,
                    port_no
                )
