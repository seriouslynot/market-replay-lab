"""Plot the Nasdaq session with one hour on either side and its busiest print window."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FixedLocator, FuncFormatter, MaxNLocator


def seconds(value):
    hours, minutes, seconds = map(int, value.split(":"))
    return hours * 3600 + minutes * 60 + seconds


def clock(value, _=None):
    return f"{int(value // 3600):02d}:{int(value // 60 % 60):02d}"


def columns(path, metrics):
    with path.open() as source:
        rows = list(csv.DictReader(source))
    return [seconds(row["time_et"]) for row in rows], [
        [int(row[metric]) for row in rows] for metric in metrics]


def render(day_file, timed_file, report_file, date, output):
    report = json.loads(report_file.read_text())
    peak = seconds(report["peak_by_production_print_count_et"])
    share_peak = seconds(report["peak_by_share_volume_et"])
    x, (prints, shares, auction, updates) = columns(
        day_file, ("production_trade_prints", "published_shares", "auction_shares", "book_update_messages"))
    timed_x, (lag,) = columns(timed_file, ("max_lag_ns",))
    lo, hi = timed_x[0], timed_x[-1] + 1

    plt.rcParams.update({
        "font.family": "DejaVu Sans", "text.color": "#182539", "axes.labelcolor": "#354863",
        "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": "#cdd8e6",
        "xtick.color": "#354863", "ytick.color": "#354863",
    })
    fig, axes = plt.subplots(3, 2, figsize=(13.4, 8.3), dpi=145)
    fig.subplots_adjust(left=.10, right=.965, top=.83, bottom=.105, wspace=.30, hspace=.47)
    fig.text(.10, .938, "Nasdaq TotalView-ITCH", fontsize=24, weight="bold")
    fig.text(.10, .894, f"{date}  ·  {report['traded_non_test_locates']:,} production symbols with trades"
             "  ·  1-second exchange-time buckets", fontsize=11, color="#47617d")
    regular_start = report["start_market_hours_ns_et"] // 1_000_000_000
    regular_end = report["end_market_hours_ns_et"] // 1_000_000_000
    left = (regular_start - 3600, regular_end + 3600)
    fig.text(.10, .848, f"SESSION WITH ±1 HOUR  ·  {clock(left[0])}–{clock(left[1])} ET",
             fontsize=10, weight="bold", color="#47617d")
    fig.text(.585, .848, "TRADE-PRINT PEAK AT 1×", fontsize=10, weight="bold", color="#47617d")

    day_tracks = ((prints, "Trade prints", 1e3, "k", "#287da4"),
                  (shares, "Published shares", 1e6, "M", "#287da4"),
                  (updates, "Book messages", 1e6, "M", "#8152b7"))
    focused = ((prints, "Trade prints", 1e3, "k", "#287da4"),
               (updates, "Book messages", 1e3, "k", "#8152b7"),
               ([value / 1e6 for value in lag], "Maximum lag (ms)", 1, "", "#b04a44"))
    for index, (series, title, divisor, suffix, color) in enumerate(day_tracks):
        ax = axes[index, 0]
        ax.plot(x, series, color=color, linewidth=.72)
        ax.axvspan(lo, hi, color="#54bdd2", alpha=.25)
        ax.axvline(peak, color="#649aa9", linewidth=.9, linestyle=":")
        if index == 1:
            ax.plot(x, auction, color="#d28539", linewidth=1, label="Auction shares")
            ax.legend(frameon=False, loc="upper left", fontsize=8)
            value = shares[x.index(share_peak)]
            ax.annotate(f"{value / 1e6:,.1f}M · {clock(share_peak)}", (share_peak, value), xytext=(-8, 6),
                        textcoords="offset points", ha="right", fontsize=9)
            ax.set_ylim(top=max(shares) * 1.20)
        ax.set_xlim(*left)
        ax.set_ylabel(title)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda n, _, d=divisor, s=suffix: f"{n / d:g}{s}" if n else "0"))

    selected = [i for i, stamp in enumerate(x) if lo <= stamp < hi]
    for index, (series, title, divisor, suffix, color) in enumerate(focused):
        ax = axes[index, 1]
        domain = timed_x if index == 2 else [x[i] for i in selected]
        values = series if index == 2 else [series[i] for i in selected]
        ax.plot(domain, values, color=color, linewidth=1.1)
        ax.axvline(peak, color="#649aa9", linewidth=.9, linestyle=":")
        if index == 0:
            value = prints[x.index(peak)]
            ax.annotate(f"{value:,} · {clock(peak)}", (peak, value), xytext=(8, 4),
                        textcoords="offset points", fontsize=9, weight="bold")
            ax.set_ylim(top=max(values) * 1.20)
        ax.set_xlim(lo, hi)
        ax.set_ylabel(title)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda n, _, d=divisor, s=suffix: f"{n / d:g}{s}" if n else "0"))

    left_ticks = sorted({*left, *range(regular_start // 3600 * 3600 + 3600, left[1], 2 * 3600)})
    right_ticks = range(((lo + 59) // 60) * 60, hi, 60)
    for index, ax in enumerate(axes.flat):
        ax.grid(axis="y", color="#e2e8f0", linewidth=.6)
        ax.set_ylim(bottom=0)
        ax.xaxis.set_major_locator(FixedLocator(left_ticks if index % 2 == 0 else right_ticks))
        ax.yaxis.set_major_locator(MaxNLocator(4))
        ax.xaxis.set_major_formatter(FuncFormatter(clock))
        ax.tick_params(labelsize=9)
    axes[-1, 0].set_xlabel("Exchange time (New York)")
    axes[-1, 1].set_xlabel("Exchange time (New York)")
    fig.text(.10, .034, "All frames in the selected window entered replay. Lag runs from source due time to the aggregation update.",
             fontsize=8, color="#47617d")
    fig.savefig(output, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=Path, required=True)
    parser.add_argument("--timed", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    render(args.day, args.timed, args.report, args.date, args.output)
