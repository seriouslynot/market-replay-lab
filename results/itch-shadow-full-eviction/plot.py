import csv
import json
import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

new = Path(__file__).resolve().parent
old = new.parent / "itch-shadow-day"
fig, (progress,cpu,memory)=plt.subplots(3,1,figsize=(10.6,8),sharex=True,layout="constrained")
fig.suptitle("Full-archive matching before and after terminal-cache eviction",fontsize=16,x=.11,ha="left")
pattern = re.compile(r"frames=(\d+).*?elapsed_s=(\d+\.\d+)")
for directory,name,color in ((old,"Rebuild for terminal cache","#a46a30"),(new,"Evict terminal history","#246ba4")):
    raw=json.loads((directory/("full-session.json" if directory == old else "report.json")).read_text())
    log=(directory/("full-session.log" if directory==old else "run.log")).read_text()
    points=[(0,0),*((float(s)/60,int(n)/1e6) for n,s in pattern.findall(log)),
            (raw["wall_ns_scan_and_matching"]/60e9,raw["frames_scanned"]/1e6)]
    x,y=zip(*points)
    progress.plot(x,y,label=name,color=color,lw=1.8)
    progress.scatter(x[-1],y[-1],s=20,color=color)
progress.set_ylabel("Frames")
progress.yaxis.set_major_formatter(FuncFormatter(lambda n,_:f"{n:g}M" if n else "0"))
progress.set_title("Same archive and worker configuration",loc="left",fontsize=11)
progress.legend(loc="upper left",frameon=False,fontsize=9)
with (new/"resources.csv").open(encoding="utf-8",newline="") as f:
    sampled=[r for r in csv.DictReader(f) if float(r["java_rss_kib"])>1e5]
x=[float(r["elapsed_s"])/60 for r in sampled]
cpu.plot(x,[float(r["java_cpu_pct"])/100 for r in sampled],label="Java",lw=.95,color="#246ba4")
cpu.plot(x,[(float(r["decoder_cpu_pct"]))/100 for r in sampled],label="Decoder",lw=.95,color="#a46a30")
cpu.axhline(10,color="#687084",lw=.7,ls="--",label="10 logical cores")
cpu.set_title("Sampled CPU use during the revised run",loc="left",fontsize=11)
cpu.set_ylabel("Core equivalents")
cpu.legend(loc="upper right",frameon=False,fontsize=8,ncol=3)
gc=(new/"gc.log").read_text()
heap=[(float(t)/60,int(m)/1024) for t,m in re.findall(r"^\[([0-9.]+)s\].*?(\d+)M->\d+M",gc,re.M)]
memory.plot([t for t,_ in heap],[n for _,n in heap],label="Heap before GC",lw=.6,color="#569bc6",alpha=.8)
memory.plot(x,[int(r["process_tree_rss_kib"])/1048576 for r in sampled],label="Process-tree RSS",lw=1,color="#266658")
memory.axhline(8,color="#687084",lw=.7,ls="--",label="8 GiB JVM heap limit")
memory.set_title("Sampled memory during the revised run",loc="left",fontsize=11)
memory.set_ylabel("GiB")
memory.set_xlabel("Elapsed wall time (minutes)")
memory.legend(loc="lower right", frameon=False,fontsize=8,ncol=3)
for axis in (progress,cpu,memory):
    axis.grid(axis="y",alpha=.18)
    axis.spines[["top","right"]].set_visible(False)
    axis.set_ylim(bottom=0)
    axis.set_xlim(left=0)
fig.savefig(new/"resources-and-throughput.png",dpi=150,bbox_inches="tight")
