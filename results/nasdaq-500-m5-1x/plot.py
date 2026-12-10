"""Plot the timestamped input and durable completion separately."""

import csv
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import StrMethodFormatter


root = Path(sys.argv[1])
report = json.loads((root / "report.json").read_text())
with (root / "per-second.csv").open() as stream:
    rows = [{key: int(value) for key, value in row.items()} for row in csv.DictReader(stream)]

x = [row["second"] for row in rows]
admitted = [row["accepted_scenarios"] for row in rows]
durable = [row["durable_scenarios"] for row in rows]
backlog = [row["accepted_backlog_at_end"] for row in rows]
peak = report["peak"]["source_second"]

fig, (opening, remaining) = plt.subplots(2, 1, figsize=(10.5, 6.1), layout="constrained")
fig.suptitle("Nasdaq-listed stock cohort on Apple M5", x=0.07, ha="left", fontsize=17)
for ax in (opening, remaining):
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", linewidth=0.6, alpha=0.3)
    ax.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))

opening.set_title("Opening burst", loc="left")
opening.axvspan(peak, peak + 1, color="#dfc2a3", alpha=0.33, ec="none")
opening.stairs(admitted, [*x, x[-1] + 1], label="Synthetic scenarios admitted", color="#175884", linewidth=1.8)
opening.stairs(durable, [*x, x[-1] + 1], label="Scenarios durably completed", color="#15816a", linewidth=1.8)
opening.set_xlim(0, min(len(x), 15))
opening.set_ylabel("Events per second")
opening.legend(frameon=False, loc="upper right")

remaining.set_title("Accepted scenarios waiting for durable completion", loc="left")
remaining.step([0, *[i + 1 for i in x]], [0, *backlog], where="post", color="#8b4e80", linewidth=1.45)
remaining.set_xlim(0, len(x))
remaining.set_ylabel("At each second end")
remaining.set_xlabel("Seconds from the 09:30 ET opening")
fig.savefig(root / "arrival-and-backlog.png", dpi=155)
