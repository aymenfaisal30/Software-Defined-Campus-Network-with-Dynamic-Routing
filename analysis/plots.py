"""Reads result CSVs from data/sample and draws the graphs and tables."""
import os

import matplotlib
matplotlib.use("Agg")                 # draw to files, no window needed
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = os.path.dirname(__file__)
DATA = os.path.join(HERE, "..", "data", "sample")
FIG = os.path.join(HERE, "figures")
os.makedirs(FIG, exist_ok=True)

POLICIES = ["hop", "ecmp", "load"]
FAIL_AT, RESTORE_AT = 10, 20          # seconds, for the time graph


def read(name):
    return pd.read_csv(os.path.join(DATA, name))


def save(fig, name):
    fig.tight_layout()
    path = os.path.join(FIG, name)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print("saved", path)


def jain(values):
    """Jain's fairness index: 1.0 = perfectly fair, near 0 = very unfair."""
    v = np.array(values, dtype=float)
    return v.sum() ** 2 / (len(v) * (v ** 2).sum())


def plot_throughput():
    df = read("throughput_runs.csv")
    stats = (df.groupby(["flows", "policy"])["throughput_mbps"]
               .agg(["mean", "std"]).reset_index())
    print("\n=== Throughput (Mbps) ===")
    print(stats.round(2).to_string(index=False))

    flows = sorted(df["flows"].unique())
    x = np.arange(len(flows))
    w = 0.25
    fig, ax = plt.subplots(figsize=(7, 4))
    for i, pol in enumerate(POLICIES):
        s = stats[stats.policy == pol].set_index("flows").loc[flows]
        ax.bar(x + (i - 1) * w, s["mean"], w, yerr=s["std"],
               capsize=3, label=pol)
    ax.set_xticks(x)
    ax.set_xticklabels(flows)
    ax.set_xlabel("Number of flows")
    ax.set_ylabel("Total throughput (Mbps)")
    ax.set_title("Throughput by routing policy")
    ax.legend()
    save(fig, "throughput.png")

    print("\n=== Load-aware gain over hop-count ===")
    for n in flows:
        hop = stats[(stats.flows == n) & (stats.policy == "hop")]["mean"].iloc[0]
        load = stats[(stats.flows == n) & (stats.policy == "load")]["mean"].iloc[0]
        print(f"{n} flows: {100 * (load - hop) / hop:+.1f}%  (goal: at least +50%)")


def plot_link_util():
    df = read("link_util.csv")
    links = list(dict.fromkeys(df["link"]))
    x = np.arange(len(links))
    w = 0.25
    fig, ax = plt.subplots(figsize=(8, 4))
    for i, pol in enumerate(POLICIES):
        s = df[df.policy == pol].set_index("link").loc[links]
        ax.bar(x + (i - 1) * w, s["util"] * 100, w, label=pol)
    ax.set_xticks(x)
    ax.set_xticklabels(links)
    ax.set_ylabel("Link utilization (%)")
    ax.set_title("How busy each link is")
    ax.legend()
    save(fig, "link_utilization.png")


def plot_timeseries():
    df = read("timeseries.csv")
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.plot(df["time_s"], df["throughput_mbps"])
    ax.axvline(FAIL_AT, color="red", linestyle="--", label="link fails")
    ax.axvline(RESTORE_AT, color="green", linestyle="--", label="link restored")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Throughput (Mbps)")
    ax.set_title("Throughput during a link failure")
    ax.legend()
    save(fig, "throughput_over_time.png")


def plot_recovery():
    df = read("recovery.csv")
    r = df["recovery_ms"]
    print("\n=== Recovery time (ms) ===")
    print(f"mean {r.mean():.0f} | std {r.std():.0f} | "
          f"min {r.min():.0f} | max {r.max():.0f}")
    print(f"under 1 second in {100 * (r < 1000).mean():.0f}% of runs")

    s = np.sort(r.values)
    y = np.arange(1, len(s) + 1) / len(s)
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.step(s, y, where="post")
    ax.axvline(1000, color="red", linestyle="--", label="1 s target")
    ax.set_xlabel("Recovery time (ms)")
    ax.set_ylabel("Fraction of runs")
    ax.set_title("Recovery time (CDF)")
    ax.legend()
    save(fig, "recovery_cdf.png")


def plot_rtt():
    df = read("rtt.csv")
    data = [df[df.policy == p]["rtt_ms"] for p in POLICIES]
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.boxplot(data, tick_labels=POLICIES)
    ax.set_ylabel("Round-trip time (ms)")
    ax.set_title("RTT by routing policy")
    save(fig, "rtt_boxplot.png")


def print_fairness():
    df = read("flow_throughput.csv")
    print("\n=== Jain's fairness index (1.0 = perfectly fair) ===")
    for pol in POLICIES:
        j = jain(df[df.policy == pol]["throughput_mbps"])
        print(f"{pol:<5} {j:.3f}")


if __name__ == "__main__":
    plot_throughput()
    plot_link_util()
    plot_timeseries()
    plot_recovery()
    plot_rtt()
    print_fairness()
    print("\nDone. Pictures are in analysis\\figures")