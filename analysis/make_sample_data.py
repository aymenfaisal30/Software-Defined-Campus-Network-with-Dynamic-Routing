"""Creates FAKE result files so we can build the graphs before real tests exist."""
import os

import numpy as np
import pandas as pd

OUT = os.path.join(os.path.dirname(__file__), "..", "data", "sample")
os.makedirs(OUT, exist_ok=True)
rng = np.random.default_rng(1)

POLICIES = ["hop", "ecmp", "load"]
BASE = {"hop": 40, "ecmp": 55, "load": 75}        # fake Mbps
SPREAD = {"hop": 0.6, "ecmp": 0.35, "load": 0.1}  # unfairness between flows


def save(df, name):
    df.to_csv(os.path.join(OUT, name), index=False)
    print("wrote", name)


# 1. Total throughput: policy, number of flows, repetition
rows = []
for pol in POLICIES:
    for flows in (4, 8, 12):
        for rep in range(1, 6):
            value = BASE[pol] * (1 + 0.1 * flows / 4) + rng.normal(0, 3)
            rows.append([pol, flows, rep, round(value, 2)])
save(pd.DataFrame(rows, columns=["policy", "flows", "rep", "throughput_mbps"]),
     "throughput_runs.csv")

# 2. Throughput of each single flow (for Jain's fairness index)
rows = []
for pol in POLICIES:
    for f in range(1, 9):
        value = BASE[pol] / 8 * (1 + rng.uniform(-SPREAD[pol], SPREAD[pol]))
        rows.append([pol, f, round(value, 2)])
save(pd.DataFrame(rows, columns=["policy", "flow_id", "throughput_mbps"]),
     "flow_throughput.csv")

# 3. Utilization of each link (0 = empty, 1 = full)
LINKS = ["s1-s3", "s1-s4", "s2-s3", "s2-s4", "s3-s5", "s4-s5"]
UTIL = {
    "hop":  [0.90, 0.10, 0.80, 0.10, 0.70, 0.10],
    "ecmp": [0.60, 0.50, 0.50, 0.40, 0.55, 0.45],
    "load": [0.50, 0.50, 0.45, 0.50, 0.50, 0.45],
}
rows = [[pol, link, u] for pol in POLICIES for link, u in zip(LINKS, UTIL[pol])]
save(pd.DataFrame(rows, columns=["policy", "link", "util"]), "link_util.csv")

# 4. Throughput over time (link fails at 10 s, comes back at 20 s)
rows = []
for t in np.arange(0, 30, 0.5):
    value = 80 + rng.normal(0, 2)
    if 10 <= t < 11:
        value = 5 + rng.normal(0, 1)
    rows.append([t, round(max(value, 0), 2)])
save(pd.DataFrame(rows, columns=["time_s", "throughput_mbps"]), "timeseries.csv")

# 5. Recovery time after link failure, 10 repetitions
rec = rng.normal(450, 80, 10).round(0)
save(pd.DataFrame({"rep": range(1, 11), "recovery_ms": rec}), "recovery.csv")

# 6. Round-trip time samples
rows = []
for pol, mean in zip(POLICIES, (30, 25, 22)):
    for v in rng.lognormal(np.log(mean), 0.25, 40):
        rows.append([pol, round(v, 2)])
save(pd.DataFrame(rows, columns=["policy", "rtt_ms"]), "rtt.csv")