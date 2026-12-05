
from os_ken.controller import ofp_event
from os_ken.controller.handler import (
    MAIN_DISPATCHER,
    set_ev_cls
)

from controller import discovery
from controller.policy_load import LoadPolicy


class CampusController(discovery.Discovery):

    def __init__(self, *args, **kwargs):

        self.load_policy = None

        super().__init__(*args, **kwargs)

        self.load_policy = LoadPolicy(self)
        self.load_policy.start()

        self.logger.info(
            "Campus controller started: F2 + F3 + F6"
        )

    # ==========================================
    # F6: RECEIVE PORT STATISTICS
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

        stats = self.load_policy.export_utilization()

        for link in stats:

            if link["src"] == sw:

                self.logger.info(
                    "LINK UTIL: %s | %.2f%% | Weight: %.4f",
                    link["link"],
                    link["util"] * 100,
                    link["weight"]
                )

    # ==========================================
    # F2 + F6: FAILED LINK CLEANUP
    # ==========================================

    def remove_link(self, src, dst, reason):

        super().remove_link(src, dst, reason)

        if self.load_policy is not None:

            self.load_policy.clear_link(src, dst)
