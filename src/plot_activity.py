"""Render an auditable historical peak chart from ItchHistory's CSV files."""
import argparse
import csv
from datetime import time
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter, MaxNLocator


def clock(value):
    value = time.fromisoformat(value)
    return value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1e6


def render(directory, session):
    with (directory / "activity.csv").open() as source:
        rows = list(csv.DictReader(source))
    with (directory / "symbols.csv").open() as source:
        symbols = list(csv.DictReader(source))
    x = [clock(row["time_et"]) for row in rows]
    step = x[1] - x[0]
    shares = [int(row["reported_shares"]) for row in rows]
    cross = [int(row["cross_shares"]) for row in rows]
    updates = [int(row["book_updates"]) for row in rows]
    active = [int(row["active_book_symbols"]) for row in rows]
    peak = max(range(len(x)), key=updates.__getitem__)
    peak_shares = max(range(len(x)), key=shares.__getitem__)
    peak_active = max(range(len(x)), key=active.__getitem__)
    metrics = {
        "date": session, "cohort": len(symbols), "bucket_seconds": step,
        "window_start_et": time.fromisoformat(rows[0]["time_et"]).isoformat(),
        "window_end_et": f"{int((x[-1]+step)//3600):02}:{int((x[-1]+step)//60%60):02}:{int((x[-1]+step)%60):02}",
        "reported_shares": sum(shares), "cross_shares": sum(cross), "visible_book_updates": sum(updates),
        "trade_prints": sum(int(row["trade_prints"]) for row in rows),
        "trade_break_messages": sum(int(row["trade_break_messages"]) for row in rows),
        "peak_updates": rows[peak], "peak_shares": rows[peak_shares], "peak_active_symbols": rows[peak_active],
    }
    for key in ("reported_shares", "cross_shares", "trade_prints", "book_updates", "trade_break_messages"):
        if sum(int(row[key]) for row in rows) != sum(int(row[key]) for row in symbols):
            raise ValueError(f"Bucket and symbol counts disagree for {key}")
    (directory / "summary.json").write_text(json.dumps(metrics, indent=2) + "\n")

    plt.rcParams.update({"font.family": "DejaVu Sans", "axes.spines.top": False,
                         "axes.spines.right": False, "axes.edgecolor": "#cbd5e1",
                         "text.color": "#182238", "axes.labelcolor": "#334155",
                         "xtick.color": "#334155", "ytick.color": "#334155"})
    figure, axes = plt.subplots(3, 1, figsize=(11.4, 7.7), dpi=170, sharex=True)
    figure.subplots_adjust(left=.10, right=.96, top=.83, bottom=.115, hspace=.26)
    figure.text(.10, .945, "Nasdaq at the open", fontsize=24, weight="bold")
    figure.text(.10, .896, f"{session}  ·  {len(symbols):,} common stocks ranked by reported share volume"
                f"  ·  {step:g}-second buckets", fontsize=11, color="#475569")
    continuous = [total - auction for total, auction in zip(shares, cross)]
    axes[0].plot(x, shares, color="#345995", linewidth=1.1, label="Reported shares")
    axes[0].fill_between(x, cross, color="#f3ad51", alpha=.55, label="Auction crosses")
    axes[0].plot(x, continuous, color="#64748b", linewidth=.75, alpha=.8, label="Excluding crosses")
    axes[0].set_ylabel("Shares")
    axes[0].legend(loc="upper right", frameon=False, ncol=3, fontsize=8)
    axes[0].set_ylim(top=max(shares) * 1.2)
    axes[1].plot(x, updates, color="#16877e", linewidth=.95)
    axes[1].set_ylabel("Book updates")
    axes[2].plot(x, active, color="#814aa5", linewidth=.9)
    axes[2].set_ylabel("Active stocks")
    axes[2].set_xlabel("Exchange time (ET)")
    for ax in axes:
        ax.grid(axis="y", color="#e2e8f0", linewidth=.6)
        ax.axvline(x[peak], color="#a3aab7", linewidth=.8, linestyle="--")
        ax.yaxis.set_major_locator(MaxNLocator(4))
        ax.set_ylim(bottom=0)
    axes[0].yaxis.set_major_formatter(FuncFormatter(lambda n, _: f"{n / 1e6:g}M" if n else "0"))
    axes[1].yaxis.set_major_formatter(FuncFormatter(lambda n, _: f"{n / 1000:g}k" if n else "0"))
    tick_start = int((x[0] + 299) // 300) * 300
    axes[2].set_xticks(range(tick_start, int(x[-1] + step) + 1, 300))
    axes[2].xaxis.set_major_formatter(FuncFormatter(lambda n, _: f"{int(n//3600):02}:{int(n//60%60):02}"))
    axes[2].set_xlim(x[0], x[-1] + step)
    for ax, data, index in ((axes[0], shares, peak_shares), (axes[1], updates, peak),
                            (axes[2], active, peak_active)):
        ax.annotate(f"{data[index]:,}", (x[index], data[index]), xytext=(11, -13),
                    textcoords="offset points", fontsize=9, weight="bold")
    figure.text(.10, .023, "Source: Nasdaq TotalView-ITCH. Volume is as disseminated. Book activity excludes standalone trade prints and crosses.",
                fontsize=8, color="#475569")
    figure.savefig(directory / "nasdaq-peaks.png", facecolor="white")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--session", required=True)
    args = parser.parse_args()
    render(args.directory, args.session)
