"""Turns the real T1 / T2 result CSVs (results/final) into figures and tables.

Run from the repo folder:   python analysis\\plots.py
Figures  -> analysis/figures/      Tables -> analysis/tables/
"""
import os

import matplotlib
matplotlib.use("Agg")                      # draw to files, no window needed
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "results", "final")
FIG = os.path.join(HERE, "figures")
TAB = os.path.join(HERE, "tables")
os.makedirs(FIG, exist_ok=True)
os.makedirs(TAB, exist_ok=True)

POLICIES = ["hop", "ecmp", "load"]
LABEL = {"hop": "Hop-count", "ecmp": "ECMP", "load": "Load-aware"}
LINK_RATE_MBPS = 10      # link speed used in the emulation (confirm in topology script)
GOAL_PCT = 50            # objective: load-aware >= +50% over hop-count


def read(name):
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        print(f"[skip] {name} not found in {DATA}")
        return None
    return pd.read_csv(path)


def save_fig(fig, name):
    fig.tight_layout()
    path = os.path.join(FIG, name)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print("saved", path)


def save_table(df, name):
    path = os.path.join(TAB, name)
    df.to_csv(path, index=False)
    print("saved", path)


def jain(values):
    """Jain's fairness index: 1.0 = perfectly fair, 1/n = one flow takes all."""
    v = np.asarray(values, dtype=float)
    return v.sum() ** 2 / (len(v) * (v ** 2).sum())


# ---------------------------------------------------------------- T1
def t1_summary():
    df = read("t1_results.csv")
    if df is None:
        return
    t = df["throughput_mbps"]
    print("\n=== T1: 50 MB TCP transfers (no failure) ===")
    print(f"transfers: {len(df)} | all received 50,000,000 bytes: "
          f"{bool((df['bytes_received'] == 50_000_000).all())}")
    print(f"throughput mean {t.mean():.2f} Mbps | std {t.std():.3f} | "
          f"min {t.min():.2f} | max {t.max():.2f}")
    print(f"time mean {df['seconds'].mean():.1f} s")
    print(f"= {100 * t.mean() / LINK_RATE_MBPS:.1f}% of a {LINK_RATE_MBPS} Mbps link")


# ---------------------------------------------------------------- T2
def throughput_staggered():
    df = read("throughput_runs.csv")
    if df is None:
        return
    stats = (df.groupby(["flows", "policy"])["throughput_mbps"]
               .agg(["mean", "std"]).reset_index())
    print("\n=== T2 staggered flows: total throughput (Mbps), 5 reps ===")
    print(stats.round(2).to_string(index=False))

    flows = sorted(df["flows"].unique())
    x = np.arange(len(flows))
    w = 0.26
    fig, ax = plt.subplots(figsize=(7, 4))
    for i, pol in enumerate(POLICIES):
        s = stats[stats.policy == pol].set_index("flows").loc[flows]
        ax.bar(x + (i - 1) * w, s["mean"], w, yerr=s["std"], capsize=3,
               label=LABEL[pol])
    ax.set_xticks(x)
    ax.set_xticklabels(flows)
    ax.set_xlabel("Number of flows")
    ax.set_ylabel("Total throughput (Mbps)")
    ax.set_title("T2: total throughput by routing policy (staggered flows)")
    ax.legend()
    save_fig(fig, "throughput_staggered.png")

    m = stats.pivot(index="flows", columns="policy", values="mean")
    rows = []
    print("\n=== Load-aware gain (objective: >= +50% over hop-count AND above ECMP) ===")
    for n in flows:
        hop, ecmp, load = m.loc[n, "hop"], m.loc[n, "ecmp"], m.loc[n, "load"]
        g_hop = 100 * (load / hop - 1)
        g_ecmp = 100 * (load / ecmp - 1)
        ok = g_hop >= GOAL_PCT and load > ecmp
        rows.append({"flows": n, "hop": round(hop, 2), "ecmp": round(ecmp, 2),
                     "load": round(load, 2), "load_vs_hop_pct": round(g_hop, 1),
                     "load_vs_ecmp_pct": round(g_ecmp, 1),
                     "ecmp_vs_hop_pct": round(100 * (ecmp / hop - 1), 1),
                     "objective_met": ok})
        print(f"{n} flows: vs hop {g_hop:+.1f}% | vs ECMP {g_ecmp:+.1f}% | "
              f"{'MET' if ok else 'NOT MET'}")
    save_table(pd.DataFrame(rows), "gain_staggered.csv")


def throughput_simultaneous():
    df = read("simultaneous_runs.csv")
    if df is None:
        return
    stats = df.groupby("policy")["throughput_mbps"].agg(["mean", "std"]).loc[POLICIES]
    print("\n=== T2 simultaneous flows (4 flows, 5 reps) ===")
    print(stats.round(2))
    g_hop = 100 * (stats.loc["load", "mean"] / stats.loc["hop", "mean"] - 1)
    g_ecmp = 100 * (stats.loc["load", "mean"] / stats.loc["ecmp", "mean"] - 1)
    print(f"load-aware vs hop {g_hop:+.1f}% | vs ECMP {g_ecmp:+.1f}%")

    fig, ax = plt.subplots(figsize=(5, 4))
    ax.bar([LABEL[p] for p in POLICIES], stats["mean"], yerr=stats["std"],
           capsize=4, color=["tab:blue", "tab:orange", "tab:green"])
    ax.set_ylabel("Total throughput (Mbps)")
    ax.set_title("T2: 4 simultaneous flows")
    save_fig(fig, "throughput_simultaneous.png")


def link_utilization():
    df = read("link_util.csv")
    if df is None:
        return
    p = df.pivot(index="link", columns="policy", values="util")[POLICIES] * 100
    p = p.sort_index()
    print("\n=== Link utilization (%) per policy ===")
    print(p.agg(["mean", "max"]).round(1))
    print("busiest link per policy:",
          {LABEL[c]: f"{p[c].idxmax()} ({p[c].max():.0f}%)" for c in POLICIES})

    x = np.arange(len(p))
    w = 0.27
    fig, ax = plt.subplots(figsize=(11, 4))
    for i, pol in enumerate(POLICIES):
        ax.bar(x + (i - 1) * w, p[pol], w, label=LABEL[pol])
    ax.set_xticks(x)
    ax.set_xticklabels(p.index, rotation=60, ha="right")
    ax.set_ylabel("Link utilization (%)")
    ax.set_title("T2: utilization of each directed link")
    ax.legend()
    save_fig(fig, "link_utilization.png")


def path_choices():
    df = read("flow_paths.csv")
    if df is None:
        return
    df["middle"] = df["path"].str.split("-").str[1]       # s3 or s4
    df["detour"] = df["path"].str.count("-") > 2           # more than 3 switches
    share = (df.groupby(["flows", "policy"])["middle"]
               .apply(lambda s: 100 * (s == "s4").mean()).unstack()[POLICIES])
    print("\n=== Share of flows routed via distribution switch s4 (%) ===")
    print(share.round(0))
    print("\n=== Share of flows on a longer detour path (%) ===")
    print(df.groupby("policy")["detour"].mean().mul(100).round(1).loc[POLICIES])

    flows = list(share.index)
    x = np.arange(len(flows))
    w = 0.26
    fig, ax = plt.subplots(figsize=(7, 4))
    for i, pol in enumerate(POLICIES):
        ax.bar(x + (i - 1) * w, share[pol], w, label=LABEL[pol])
    ax.set_xticks(x)
    ax.set_xticklabels(flows)
    ax.set_xlabel("Number of flows")
    ax.set_ylabel("Flows routed via s4 (%)")
    ax.set_title("How each policy spreads flows (the rest use s3)")
    ax.legend()
    save_fig(fig, "path_choices.png")


def rtt_plot():
    df = read("rtt.csv")
    if df is None:
        return
    print("\n=== RTT (ms) ===")
    print(df.groupby("policy")["rtt_ms"].agg(["mean", "std", "min", "max"])
            .loc[POLICIES].round(2))
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.boxplot([df[df.policy == p]["rtt_ms"] for p in POLICIES])
    ax.set_xticks(range(1, len(POLICIES) + 1))
    ax.set_xticklabels([LABEL[p] for p in POLICIES])
    ax.set_ylabel("Round-trip time (ms)")
    ax.set_title("RTT by routing policy")
    save_fig(fig, "rtt_boxplot.png")


def fairness():
    df = read("flow_throughput.csv")
    if df is None:
        return
    parts = df["flow_id"].astype(str).str.split("_", expand=True)
    df["flows"] = parts[0].astype(int)
    df["rep"] = parts[1].astype(int)
    per_rep = (df.groupby(["policy", "flows", "rep"])["throughput_mbps"]
                 .apply(jain).reset_index(name="jain"))
    table = (per_rep.groupby(["flows", "policy"])["jain"].mean()
                    .unstack()[POLICIES].round(3))
    print("\n=== Jain's fairness index per flow count (1.0 = perfectly fair) ===")
    print(table)
    save_table(table.reset_index(), "fairness.csv")

    flows = list(table.index)
    x = np.arange(len(flows))
    w = 0.26
    fig, ax = plt.subplots(figsize=(7, 4))
    for i, pol in enumerate(POLICIES):
        ax.bar(x + (i - 1) * w, table[pol], w, label=LABEL[pol])
    ax.set_xticks(x)
    ax.set_xticklabels(flows)
    ax.set_xlabel("Number of flows")
    ax.set_ylabel("Jain's fairness index")
    ax.set_ylim(0.5, 1.02)
    ax.set_title("Fairness between flows")
    ax.legend()
    save_fig(fig, "fairness.png")


if __name__ == "__main__":
    t1_summary()
    throughput_staggered()
    throughput_simultaneous()
    link_utilization()
    path_choices()
    rtt_plot()
    fairness()
    print("\nDone. Figures: analysis/figures   Tables: analysis/tables")