
import time
import ipaddress

from os_ken.controller import ofp_event
from os_ken.controller.handler import (
    CONFIG_DISPATCHER,
    MAIN_DISPATCHER,
    DEAD_DISPATCHER,
    set_ev_cls
)
from os_ken.lib.packet import (
    packet,
    ethernet,
    arp,
    ipv4,
    ether_types,
    lldp
)

from controller import discovery_f2


class Discovery(discovery_f2.Discovery):

    STABILIZATION_TIME = 2

    def __init__(self, *args, **kwargs):

        self.hosts = {}
        self.inter_switch_ports = set()
        self.last_topology_change = time.monotonic()
        self.host_learning_ready = False

        super().__init__(*args, **kwargs)

        self.logger.info("F3 host tracking enabled")

    # ==========================================
    # F3: SWITCH REGISTRATION
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPStateChange,
        [MAIN_DISPATCHER, DEAD_DISPATCHER]
    )
    def switch_state_handler(self, ev):

        with self.lock:

            super().switch_state_handler(ev)

            self.last_topology_change = time.monotonic()
            self.host_learning_ready = False

            if ev.state == DEAD_DISPATCHER:

                sw = f"s{ev.datapath.id}"

                for ip, host in list(self.hosts.items()):

                    if host[2] == sw:
                        self.hosts.pop(ip, None)

    # ==========================================
    # F3: TABLE-MISS RULE
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPSwitchFeatures,
        CONFIG_DISPATCHER
    )
    def switch_features_handler(self, ev):

        super().switch_features_handler(ev)

        dp = ev.msg.datapath
        ofp = dp.ofproto
        parser = dp.ofproto_parser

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
                priority=0,
                match=parser.OFPMatch(),
                instructions=instructions
            )
        )

    # ==========================================
    # F3: TOPOLOGY STABILIZATION
    # ==========================================

    def topology_is_stable(self):

        elapsed = (
            time.monotonic()
            - self.last_topology_change
        )

        if elapsed < self.STABILIZATION_TIME:
            return False

        if len(self.datapaths) != 6:
            return False

        # Require all campus links at initial startup.
        if not self.host_learning_ready:
            if len(self.link_ports) != 18:
                return False

            self.host_learning_ready = True

        return True

    # ==========================================
    # F3: HOST-FACING PORT IDENTIFICATION
    # ==========================================

    def is_host_port(self, dp, port_no):

        sw = f"s{dp.id}"
        port = dp.ports.get(port_no)

        if port is None:
            return False

        if not self.port_is_up(dp, port):
            return False

        if (sw, port_no) in self.inter_switch_ports:
            return False

        return True

    def get_host_ports(self):

        result = []

        for dp in list(self.datapaths.values()):

            for port in list(dp.ports.values()):

                if self.is_host_port(dp, port.port_no):

                    result.append(
                        (dp, port.port_no)
                    )

        return result

    # ==========================================
    # F3: HOST NAME
    # ==========================================

    def host_name(self, ip):

        names = {
            "10.0.0.1": "h1",
            "10.0.0.2": "h2",
            "10.0.0.3": "h3",
            "10.0.0.4": "h4",
            "10.0.0.5": "srv1",
            "10.0.0.6": "srv2"
        }

        return names.get(ip, ip)

    # ==========================================
    # F3: DYNAMIC HOST LEARNING
    # ==========================================

    def learn_host(self, ip, mac, dp, port_no):

        try:
            address = ipaddress.IPv4Address(ip)

            if address not in ipaddress.IPv4Network(
                "10.0.0.0/24"
            ):
                return

            if address in (
                ipaddress.IPv4Address("10.0.0.0"),
                ipaddress.IPv4Address("10.0.0.255")
            ):
                return

        except ValueError:
            return

        if not self.topology_is_stable():
            return

        if not self.is_host_port(dp, port_no):
            return

        sw = f"s{dp.id}"

        record = (
            self.host_name(ip),
            mac,
            sw,
            port_no
        )

        old_record = self.hosts.get(ip)

        self.hosts[ip] = record

        if old_record != record:

            self.logger.info(
                "HOST LEARNED: %s | IP=%s | MAC=%s | "
                "Switch=%s | Port=%s",
                record[0],
                ip,
                mac,
                sw,
                port_no
            )

            self.logger.info(
                "Current hosts: %s",
                self.hosts
            )

    # ==========================================
    # F3: PACKET-OUT HELPER
    # ==========================================

    def send_packet(self, dp, port_no, data):

        ofp = dp.ofproto
        parser = dp.ofproto_parser

        dp.send_msg(
            parser.OFPPacketOut(
                datapath=dp,
                buffer_id=ofp.OFP_NO_BUFFER,
                in_port=ofp.OFPP_CONTROLLER,
                actions=[
                    parser.OFPActionOutput(port_no)
                ],
                data=data
            )
        )

    # ==========================================
    # F3: PROXY ARP
    # ==========================================

    def send_arp_reply(self, dp, port_no, request):

        target = self.hosts.get(request.dst_ip)

        if target is None:
            return False

        target_mac = target[1]

        reply = packet.Packet()

        reply.add_protocol(
            ethernet.ethernet(
                dst=request.src_mac,
                src=target_mac,
                ethertype=ether_types.ETH_TYPE_ARP
            )
        )

        reply.add_protocol(
            arp.arp(
                opcode=arp.ARP_REPLY,
                src_mac=target_mac,
                src_ip=request.dst_ip,
                dst_mac=request.src_mac,
                dst_ip=request.src_ip
            )
        )

        reply.serialize()

        self.send_packet(
            dp,
            port_no,
            reply.data
        )

        self.logger.info(
            "PROXY ARP: %s requested %s",
            request.src_ip,
            request.dst_ip
        )

        return True

    # ==========================================
    # F3: CONTROLLED ARP FORWARDING
    # ==========================================

    def forward_unknown_arp(self, msg):

        incoming_dp = msg.datapath
        incoming_port = msg.match["in_port"]

        for dp, port_no in self.get_host_ports():

            if (
                dp.id == incoming_dp.id
                and port_no == incoming_port
            ):
                continue

            self.send_packet(
                dp,
                port_no,
                msg.data
            )

        self.logger.info(
            "Unknown ARP forwarded to host-facing ports"
        )

    # ==========================================
    # F3: ARP HANDLER
    # ==========================================

    def handle_arp(self, msg, a):

        dp = msg.datapath
        port_no = msg.match["in_port"]

        if not self.topology_is_stable():
            return

        if not self.is_host_port(dp, port_no):
            return

        self.learn_host(
            a.src_ip,
            a.src_mac,
            dp,
            port_no
        )

        if a.opcode == arp.ARP_REQUEST:

            answered = self.send_arp_reply(
                dp,
                port_no,
                a
            )

            if not answered:
                self.forward_unknown_arp(msg)

        elif a.opcode == arp.ARP_REPLY:

            destination = self.hosts.get(a.dst_ip)

            if destination is None:
                return

            dst_switch = destination[2]
            dst_port = destination[3]

            dst_dp = self.datapaths.get(
                int(dst_switch[1:])
            )

            if dst_dp is not None:

                if self.is_host_port(dst_dp, dst_port):

                    self.send_packet(
                        dst_dp,
                        dst_port,
                        msg.data
                    )

    # ==========================================
    # F2 + F3: PACKET-IN HANDLER
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPPacketIn,
        MAIN_DISPATCHER
    )
    def packet_in_handler(self, ev):

        msg = ev.msg
        dp = msg.datapath
        port_no = msg.match["in_port"]

        pkt = packet.Packet(msg.data)

        with self.lock:

            # LLDP discovery
            if pkt.get_protocol(lldp.lldp) is not None:

                previous = dict(self.link_endpoints)

                super().packet_in_handler(ev)

                for link, endpoints in self.link_endpoints.items():

                    src, dst = link
                    src_port, dst_port = endpoints

                    self.inter_switch_ports.add(
                        (src, src_port)
                    )

                    self.inter_switch_ports.add(
                        (dst, dst_port)
                    )

                if previous != self.link_endpoints:

                    self.last_topology_change = (
                        time.monotonic()
                    )

                return

            # Host learning starts after stabilization
            if not self.topology_is_stable():
                return

            if not self.is_host_port(dp, port_no):
                return

            eth = pkt.get_protocol(
                ethernet.ethernet
            )

            if eth is None:
                return

            # ARP packets
            a = pkt.get_protocol(arp.arp)

            if a is not None:

                self.handle_arp(msg, a)

                return

            # IPv4 host learning
            ip4 = pkt.get_protocol(ipv4.ipv4)

            if ip4 is not None:

                self.learn_host(
                    ip4.src,
                    eth.src,
                    dp,
                    port_no
                )

    # ==========================================
    # F2 + F3: LINK REMOVAL
    # ==========================================

    def remove_link(self, src, dst, reason):

        with self.lock:

            existed = (
                (src, dst) in self.link_ports
                or (dst, src) in self.link_ports
            )

            super().remove_link(src, dst, reason)

            if existed:

                self.last_topology_change = (
                    time.monotonic()
                )

            # Previously discovered inter-switch ports
            # remain classified as inter-switch ports.

    # ==========================================
    # F3: REMOVE HOSTS ON FAILED PORTS
    # ==========================================

    @set_ev_cls(
        ofp_event.EventOFPPortStatus,
        MAIN_DISPATCHER
    )
    def port_status_handler(self, ev):

        with self.lock:

            super().port_status_handler(ev)

            msg = ev.msg
            dp = msg.datapath
            sw = f"s{dp.id}"

            port = msg.desc

            if (
                msg.reason == dp.ofproto.OFPPR_DELETE
                or not self.port_is_up(dp, port)
            ):

                for ip, host in list(self.hosts.items()):

                    if (
                        host[2] == sw
                        and host[3] == port.port_no
                    ):

                        self.hosts.pop(ip, None)

                        self.logger.info(
                            "HOST REMOVED: %s",
                            ip
                        )
