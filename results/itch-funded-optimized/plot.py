"""Render the late-session comparison from aggregate measurements only."""
import csv
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

folder = Path(__file__).resolve().parent
with (folder / 'late-session.csv').open() as f:
    rows = list(csv.DictReader(f))

ink, muted, old, new = '#132c3d', '#486276', '#617990', '#007b6a'
fig, ax = plt.subplots(figsize=(11, 5.4))
fig.subplots_adjust(left=.24, right=.90, top=.73, bottom=.14)
fig.text(.04, .91, 'The baseline sped up as the new run slowed down', fontsize=19, weight='bold', color=ink)
fig.text(.04, .84, 'Replay seconds for the same source frames within each pair    /    Lower is faster',
         color=muted, fontsize=12)
fig.legend(handles=[Patch(color=old, label='Baseline'), Patch(color=new, label='Reusable encoder')],
           ncol=2, frameon=False, loc='upper left', bbox_to_anchor=(.032,.824), labelcolor=ink)
ax.axhspan(.5, 1.5, color='#fff1d6', zorder=0)
for j, (key, color) in enumerate([('baseline', old), ('optimized', new)]):
    for i, r in enumerate(rows):
        seconds = float(r[key + '_seconds'])
        y = i + (j - .5) * .35
        ax.barh(y, seconds, height=.28, color=color)
        ax.text(seconds+3, y, f'{seconds:.2f}', va='center', color=color, weight='bold')
ax.set_yticks(range(len(rows)), [r['from_et'][:8]+' – '+r['to_et'][:8] for r in rows], color=ink)
ax.set_xlim(0, 265)
ax.set_ylim(4.54, -.54)
ax.spines[:].set_visible(False)
ax.tick_params(length=0, pad=9)
ax.set_xticks([])
ax.get_yticklabels()[1].set_weight('bold')
fig.text(.04, .049, 'Source time in New York  ·  First two pairs cover 40M frames each. Remaining pairs cover 20M each.',
         color=muted, fontsize=10)
fig.savefig(folder / 'late-session.png', dpi=150, facecolor='white')
