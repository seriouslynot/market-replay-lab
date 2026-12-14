"""Render the GitHub figures from aggregate CSVs only."""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import FuncFormatter, PercentFormatter

ROOT = Path(__file__).resolve().parent
INK, BLUE, LIGHT, TEAL, RUST = "#17324a", "#31648d", "#b4cfe0", "#007a70", "#b6492e"
plt.rcParams.update({"text.color": INK, "axes.labelcolor": INK, "axes.titleweight": "bold",
                     "xtick.color": INK, "ytick.color": INK, "font.size": 10})


def data(name):
    with (ROOT / name).open() as file:
        return list(csv.DictReader(file))


def clean(ax):
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0, pad=5)
    ax.set_axisbelow(True)


def market():
    fig, (price, ages, depth) = plt.subplots(3, 1, figsize=(10, 9), height_ratios=[1.25, 1, 1.4])
    fig.subplots_adjust(left=.16, right=.96, top=.89, bottom=.06, hspace=.75)
    fig.text(.04, .952, "How long does a quote stay visible?", fontsize=18, weight="bold")
    fig.text(.04, .921, "Nasdaq ITCH    /    10 December 2025    /    New York time", color=BLUE)
    for ax in (price, ages, depth):
        clean(ax)
    rows = data("cfa-minutes.csv")
    minute = [int(r["minute_et"][:2]) * 60 + int(r["minute_et"][3:5]) for r in rows]
    price.bar(minute, [int(r["replacements"]) for r in rows], color=TEAL, width=1)
    ticks = [570, 630, 690, 750, 810, 840]
    price.set_xticks(ticks, [f"{m // 60:02}:{m % 60:02}" for m in ticks])
    price.set_xlim(567, 843)
    price.set_title("One CFA sell chain   /   100 shares, 23,983 price changes, zero observed fills", loc="left", fontsize=11)
    price.set_ylabel("Changes / min")
    price.grid(axis="y", alpha=.25)
    keys = ["regular", "15:50:00", "16:00:02"]
    rows = {r["group"]: r for r in data("chains.csv")}
    ages.set_yticks([2, 1, 0], ["09:30 to 16:00", "15:50:00", "16:00:02"])
    ages.set_title("Time from first add to deletion   /   all symbols, linked through replacements", loc="left", fontsize=11, pad=28)
    for y, key in zip([2, 1, 0], keys):
        row = rows[key]
        boundaries = [0] + [int(row[k]) / int(row["D"]) for k in ("ageLt100ms", "ageLt1000ms", "ageLt600000ms", "D")]
        for j, (color, label) in enumerate(zip([TEAL, "#75c2ae", LIGHT, INK], ["<100 ms", "100 ms to 1 s", "1 s to 10 min", "10 min or more"])):
            share = boundaries[j+1] - boundaries[j]
            ages.barh(y, share, left=boundaries[j], height=.7, color=color, label=label if y == 2 else None)
            if share >= .08:
                ages.text(boundaries[j] + share/2, y, f"{share:.1%}", va="center", ha="center",
                          color="white" if j in (0, 3) else INK)
    ages.set_xlim(0, 1)
    ages.set_xticks([])
    ages.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, .99), ncol=4, fontsize=9)
    samples = data("depth.csv")
    y = np.arange(len(samples))
    depth.set_title("Best bid and ask size by current reference age   /   one sample per second", loc="left", fontsize=11, pad=28)
    for col, label, color in [("age100ms", "At least 100 ms", LIGHT), ("age1s", "At least 1 s", BLUE),
                               ("age10s", "At least 10 s", TEAL)]:
        share = [int(row[col]) / int(row["top_shares"]) for row in samples]
        depth.barh(y, share, color=color, label=label, height=.7)
        if col == "age1s":
            for i, value in enumerate(share):
                depth.text(value + .008, i, f"{value:.1%}", va="center", color=INK, fontsize=9)
    depth.set_yticks(y, [r["symbol"] for r in samples])
    depth.invert_yaxis()
    depth.xaxis.set_major_formatter(PercentFormatter(1))
    depth.set_xlim(0, 1)
    depth.legend(frameon=False, loc="lower left", bbox_to_anchor=(0, .99), ncol=3, fontsize=9)
    fig.savefig(ROOT / "order-life.png", dpi=150)
    plt.close(fig)


def engineering():
    fig, (load, peak) = plt.subplots(2, 1, figsize=(10, 7.2))
    fig.subplots_adjust(left=.2, right=.95, top=.84, bottom=.10, hspace=.8)
    fig.text(.045, .938, "Which worker sets the pace?", fontsize=18, weight="bold")
    fig.text(.045, .899, "Nasdaq ITCH    /    10 December 2025    /    eight journal files", color=BLUE)
    for ax in (load, peak):
        clean(ax)
    workers = data("workers.csv")
    x = np.arange(len(workers))
    for offset, field, label, color in [(-.19, "records", "Share of rows", BLUE), (.19, "wait_ns", "Share of reader wait", RUST)]:
        values = np.array([int(r[field]) for r in workers])
        share = values / values.sum()
        load.bar(x+offset, share, width=.38, color=color, label=label)
        for i, value in enumerate(share):
            load.text(i+offset, value+.02, f"{value:.1%}", ha="center", fontsize=8)
    load.set_title("Recorded full session   /   reader waits for a free worker buffer", loc="left", fontsize=11)
    load.set_ylim(0, 1)
    load.set_xticks(x, [f"W{i}" for i in x])
    load.yaxis.set_major_formatter(PercentFormatter(1))
    load.legend(frameon=False, loc="upper left", ncol=2)
    rows = data("routing.csv")
    for i, row in enumerate(rows):
        small = int(row["p99_busiest_rows"])
        big = int(row["peak_rows"])
        peak.plot([small, big], [i, i], lw=2, color=LIGHT)
        for value, color, label in [(small, TEAL, "P99"), (big, RUST, "Maximum")]:
            peak.scatter(value, i, color=color, label=label if i == 0 else None, s=48, zorder=3)
            peak.text(value+12000, i, f"{value:,}", va="center", fontsize=9)
    peak.set_yticks(range(4), ["Recorded", "Morning weights", "W7 to W0", "W7 spread over 7"])
    peak.set_title("Busiest worker per second   /   noon to 16:00:05 ET, fixed journal rows", loc="left", fontsize=11, pad=28)
    peak.set_ylim(3.5, -.5)
    peak.set_xlim(0, 690000)
    peak.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v/1000:g}k" if v else "0"))
    peak.set_xlabel("Journal rows per second of source time")
    peak.legend(loc="lower left", bbox_to_anchor=(0, .99), ncol=2, frameon=False)
    fig.savefig(ROOT / "workers.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    market()
    engineering()
