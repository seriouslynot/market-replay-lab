"""Plot actual Nasdaq close book replay against the earlier trade-peak input."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter, MaxNLocator


def read(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def render(close, trade, summary, output):
    close_rows, trade_rows = read(close), read(trade)
    report = json.loads(summary.read_text())
    if len(close_rows) != 300 or len(trade_rows) != 300:
        raise ValueError("Expected the two recorded five-minute windows")

    def metric(rows, name, units=1):
        return [int(row[name]) / units for row in rows]

    time = list(range(-150, 150))
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "text.color": "#162842",
        "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": "#d3ddeb",
        "axes.labelcolor": "#445777", "xtick.color": "#445777", "ytick.color": "#445777",
    })
    figure, (traffic, backlog, lag) = plt.subplots(3, 1, figsize=(11.8, 8), dpi=155, sharex=True)
    figure.subplots_adjust(left=.13, right=.97, top=.83, bottom=.10, hspace=.27)
    figure.text(.13, .942, "Nasdaq close at original speed", fontsize=25, weight="bold")
    figure.text(.13, .891, f"2025-12-10  ·  Apple M5  ·  {report['book_updates']:,} book updates applied",
                fontsize=11, color="#465b7a")
    traffic.plot(time, metric(close_rows, "book_updates_due"), color="#365f91", linewidth=1.4,
                 label="16:00:02 · book updates due")
    traffic.plot(time, metric(close_rows, "book_updates_applied"), color="#825cb7", linewidth=1,
                 linestyle="--", label="16:00:02 · book updates applied")
    traffic.plot(time, metric(trade_rows, "book_update_messages"), color="#219d9a", linewidth=1,
                 label="15:50:00 · book messages counted")
    traffic.set_ylabel("Messages per second")
    traffic.legend(frameon=False, loc="upper left", fontsize=8.5)

    backlog.fill_between(time, metric(close_rows, "peak_backlog"), color="#e1a66f", alpha=.65,
                         label="Maximum within second")
    backlog.plot(time, metric(close_rows, "backlog_at_second_end"), color="#9e4828", linewidth=1.15,
                 label="Pending at second end")
    backlog.set_ylabel("Pending book updates")
    backlog.legend(frameon=False, loc="upper left", fontsize=8.5)

    lag.plot(time, metric(close_rows, "p99_lag_ns", 1e6), color="#5b4c9d", linewidth=1.3,
             label="Close book application · P99")
    lag.plot(time, metric(close_rows, "max_lag_ns", 1e6), color="#c67043", linewidth=.9,
             label="Close book application · max")
    lag.plot(time, metric(trade_rows, "max_lag_ns", 1e6), color="#219d9a", linewidth=1,
             label="15:50 aggregation · max")
    lag.set_ylabel("Due to completion (ms)")
    lag.set_xlabel("Seconds from each window's center")
    lag.legend(frameon=False, loc="upper left", fontsize=8.5)
    for ax in (traffic, backlog, lag):
        ax.axvline(0, linewidth=.8, linestyle=":", color="#8c9aba")
        ax.grid(axis="y", linewidth=.6, color="#e4e9f0")
        ax.set_ylim(bottom=0)
        ax.yaxis.set_major_locator(MaxNLocator(5))
    for ax in (traffic, backlog):
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    lag.set_xticks(range(-150, 151, 30))
    lag.set_xlim(-150, 150)
    figure.text(.13, .027, "Nasdaq TotalView-ITCH 5.0  ·  one-second buckets  ·  the earlier run aggregated messages",
                fontsize=8, color="#465b7a")
    figure.savefig(output, facecolor="white")
    plt.close(figure)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("close", "trade", "summary", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    render(args.close, args.trade, args.summary, args.output)
