"""Draw the measured throughput comparison with independent workload scales."""
import csv
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
import numpy as np

folder = Path(__file__).resolve().parent
with (folder / "metrics.csv").open() as f:
    rows = list(csv.DictReader(f))
assert len(rows) == 9
ink = "#183552"
muted = "#50657a"
colors = ["#36648b", "#9a6141", "#078176"]
fig, axes = plt.subplots(1, 3, figsize=(12, 5.2), dpi=160)
fig.subplots_adjust(left=.06, right=.98, bottom=.255, top=.688, wspace=.12)
fig.text(.037,.905,"How quickly did the funded engine process each window?",size=17,weight="bold",color=ink)
fig.text(.037,.846,"Thousands of book updates per second   /   All symbols   /   Full speed   /   10 Dec 2025 ET",
         color=muted,size=11)
fig.legend(handles=[Patch(color=c,label=s) for c,s in zip(colors,["Original 8", "Reassigned 8", "Scheduled 8 + 1"])],
           ncol=3,frameon=False,loc="center left",bbox_to_anchor=(.028,.777),fontsize=10,labelcolor=ink)
limit=max(int(row["updates_s"]) for row in rows)/1000
for i, (panel,label,window) in enumerate(zip(axes, ["open","middle","close"],["09:30–09:40","14:33–14:43","15:55–16:05"])):
    section = [row for row in rows if row["window"] == label]
    panel.set_title(window,color=ink,weight="bold",size=12,pad=7)
    x = np.arange(3)
    rates = np.array([int(r["updates_s"]) / 1000 for r in section])
    panel.bar(x,rates,color=colors,width=.73)
    panel.set_ylim(0,limit*1.165)
    panel.set_yticks(np.arange(0,limit+1,200))
    panel.grid(axis="y",color="#dfe6ec",linewidth=.7)
    panel.set_axisbelow(True)
    panel.set_xticks(x, [f"{float(r['elapsed_s']):.1f} s" for r in section])
    if i: panel.set_yticklabels([])
    panel.spines[:].set_visible(False)
    panel.tick_params(colors=muted,length=0,pad=7)
    for j, val in enumerate(rates):
        panel.text(j,val+limit*.037, f"{val:.0f}k",ha="center",weight="bold",color=ink)
    panel.text(.5,-.245, f"{int(section[0]['updates'])/1e6:.2f}M updates",color=muted,ha="center",transform=panel.transAxes)
fig.text(.036,.052,"Bar height shows throughput. Times below the bars include matching, test accounts and durable writes. Warm-up is separate.",
         size=10,color=muted)
fig.savefig(folder / "trials.png")
