
import time
import threading

from os_ken.lib import hub


class LoadPolicy:

    POLL_INTERVAL = 2
    ALPHA = 0.5
    BETA = 9
    HERD_PENALTY = 0.1

    def __init__(self, discovery, beta=9):

        self.discovery = discovery
        self.beta = beta

        self.previous_stats = {}
        self.utilization = {}
        self.provisional = {}

        self.lock = threading.RLock()

        self.running = False
        self.poll_thread = None

        # Link capacities in Mbps, from campus topology
        physical_links = [
            ("s1", "s2", 10),
            ("s3", "s1", 10),
            ("s3", "s2", 10),
            ("s4", "s1", 10),
            ("s4", "s2", 10),
            ("s5", "s3", 20),
            ("s5", "s4", 20),
            ("s6", "s3", 20),
            ("s6", "s4", 20)
        ]

        self.capacity = {}

        for a, b, mbps in physical_links:

            self.capacity[(a, b)] = mbps * 1_000_000
            self.capacity[(b, a)] = mbps * 1_000_000

    # ==========================================
    # F6: START AND STOP STATISTICS POLLER
    # ==========================================

    def start(self):

        if self.running:
            return

        self.running = True
        self.poll_thread = hub.spawn(self.poll_loop)

        self.discovery.logger.info(
            "F6 statistics poller started"
        )

    def stop(self):

        self.running = False

    # ==========================================
    # F6: REQUEST PORT STATISTICS
    # ==========================================

    def request_stats(self, dp):

        ofp = dp.ofproto
        parser = dp.ofproto_parser

        request = parser.OFPPortStatsRequest(
            dp,
            0,
            ofp.OFPP_ANY
        )

        dp.send_msg(request)

    # ==========================================
    # F6: PERIODIC POLLING
    # ==========================================

    def poll_loop(self):

        while self.running:

            with self.discovery.lock:

                datapaths = list(
                    self.discovery.datapaths.values()
                )

            for dp in datapaths:

                self.request_stats(dp)

            hub.sleep(self.POLL_INTERVAL)

    # ==========================================
    # F6: PROCESS PORT STATISTICS
    # ==========================================

    def handle_port_stats(self, msg):

        dp = msg.datapath
        sw = f"s{dp.id}"

        now = time.monotonic()

        with self.discovery.lock:

            if self.discovery.datapaths.get(dp.id) is not dp:
                return

            link_ports = dict(
                self.discovery.link_ports
            )

        port_to_link = {
            port: (src, dst)
            for (src, dst), port in link_ports.items()
            if src == sw
        }

        with self.lock:

            for stat in msg.body:

                port_no = stat.port_no

                link = port_to_link.get(port_no)

                if link is None:
                    continue

                capacity = self.capacity.get(link)

                if capacity is None:
                    continue

                tx_bytes = stat.tx_bytes

                stat_key = (dp.id, port_no)

                previous = self.previous_stats.get(
                    stat_key
                )

                self.previous_stats[stat_key] = (
                    tx_bytes,
                    now,
                    dp,
                    link
                )

                # First measurement establishes baseline
                if previous is None:
                    continue

                old_bytes, old_time, old_dp, old_link = previous

                # Ignore stale counters after reconnection
                if old_dp is not dp or old_link != link:
                    self.utilization.pop(link, None)
                    self.provisional.pop(link, None)
                    continue

                elapsed = now - old_time

                if elapsed <= 0:
                    continue

                delta_bytes = tx_bytes - old_bytes

                # Handle counter resets
                if delta_bytes < 0:
                    self.utilization.pop(link, None)
                    self.provisional.pop(link, None)
                    continue

                # Convert bytes into bits per second
                rate_bps = (
                    delta_bytes * 8 / elapsed
                )

                raw_util = rate_bps / capacity

                # Clamp utilization between 0 and 1
                raw_util = max(
                    0.0,
                    min(1.0, raw_util)
                )

                # EWMA smoothing
                old_util = self.utilization.get(
                    link,
                    raw_util
                )

                smooth_util = (
                    self.ALPHA * raw_util
                    + (1 - self.ALPHA) * old_util
                )

                self.utilization[link] = smooth_util

                # New measurement replaces provisional load
                self.provisional.pop(link, None)

                self.discovery.logger.debug(
                    "LINK UTIL: %s -> %s | %.2f%%",
                    link[0],
                    link[1],
                    smooth_util * 100
                )

    # ==========================================
    # F6: GET CURRENT LINK UTILIZATION
    # ==========================================

    def get_utilization(self, src, dst):

        with self.lock:

            return self.utilization.get(
                (src, dst),
                0.0
            )

    # ==========================================
    # F6: DYNAMIC LINK WEIGHT
    # ==========================================

    def get_weight(self, src, dst):

        link = (src, dst)

        with self.lock:

            measured = self.utilization.get(
                link,
                0.0
            )

            reserved = self.provisional.get(
                link,
                0.0
            )

            effective_util = min(
                1.0,
                measured + reserved
            )

            return 1 + self.beta * effective_util

    # ==========================================
    # F6: BUILD WEIGHTED ROUTING GRAPH
    # ==========================================

    def weighted_graph(self, policy="load"):

        with self.discovery.lock:

            graph = {
                src: dict(neighbors)
                for src, neighbors
                in self.discovery.graph.items()
            }

        result = {}

        for src, neighbors in graph.items():

            result[src] = {}

            for dst in neighbors:

                if policy == "load":

                    weight = self.get_weight(
                        src,
                        dst
                    )

                else:

                    # Hop-count and ECMP policies
                    weight = 1

                result[src][dst] = weight

        return result

    # ==========================================
    # F6: HERD-EFFECT PREVENTION
    # ==========================================

    def reserve_path(self, path):

        if not path or len(path) < 2:
            return

        with self.lock:

            for src, dst in zip(path, path[1:]):

                link = (src, dst)

                old_penalty = self.provisional.get(
                    link,
                    0.0
                )

                self.provisional[link] = min(
                    1.0,
                    old_penalty + self.HERD_PENALTY
                )

    # ==========================================
    # F6: REMOVE STALE LINK STATISTICS
    # ==========================================

    def clear_link(self, src, dst):

        with self.lock:

            for link in [(src, dst), (dst, src)]:

                self.utilization.pop(link, None)
                self.provisional.pop(link, None)

                for key, record in list(
                    self.previous_stats.items()
                ):

                    if record[3] == link:
                        self.previous_stats.pop(
                            key,
                            None
                        )

    # ==========================================
    # F6: EXPORT STATISTICS FOR API / EXPERIMENTS
    # ==========================================

    def export_utilization(self):

        with self.discovery.lock:

            links = list(
                self.discovery.link_ports
            )

        with self.lock:

            return [
                {
                    "src": src,
                    "dst": dst,
                    "link": f"{src}->{dst}",
                    "util": self.utilization.get(
                        (src, dst),
                        0.0
                    ),
                    "weight": self.get_weight(src, dst)
                }
                for src, dst in links
            ]
