"""Prepare a traceable report for the specific window. Never infer unrecorded data."""
import json, sys, re, datetime as dt, csv, hashlib
from collections import Counter
from pathlib import Path
def read(p):return json.loads(Path(p).read_text())
def stamp(t):return dt.datetime.fromtimestamp(t/1000,dt.timezone.utc).isoformat()
n=int(sys.argv[1]); dst=Path(sys.argv[2])
w=read('window.json');start=w['start'];stop=start+n*60000
import os
selected=set(read(os.environ['SELECTION'])) if 'SELECTION' in os.environ else set()
if selected:stop=max(selected)+60000
metas=[read(f) for f in sorted(Path('minutes').glob('*.json')) if start<=int(f.name.split('-')[0])<stop]
if selected:metas=[m for m in metas if m['minute'] in selected]
secs=Counter();products=Counter();minutes=Counter();issues=[]
for v in metas:
    minutes[v['minute']]+=1
    if sum(v['seconds'])!=v['orders']:issues.append('second counts '+v['file'])
    for i,q in enumerate(v['seconds']):secs[v['minute']+i*1000]+=q
    products.update(v['perMarket'])
    if v['gaps']:issues.append('sequence gap '+v['file'])
all_minutes=selected or set(range(start,stop,60000))
missing=sorted(all_minutes-set(minutes))
repeat=[k for k,v in minutes.items() if v>1]
if missing:issues.append(f'{len(missing)} absent minutes')
if repeat:issues.append(f'{len(repeat)} multi-part minutes')
history=[json.loads(x) for x in Path('capture.ndjson').read_text().splitlines()]
for e in history:
    if dt.datetime.fromisoformat(e['time'].replace('Z','+00:00')).timestamp()*1000<stop and e['k'] in ('space_limit','closed','disk_error','buffer_limit','socket_error','connection_error','gap','control'):issues.append(e)
if sum(e['k']=='boot' and dt.datetime.fromisoformat(e['time'].replace('Z','+00:00')).timestamp()*1000<stop for e in history)>1:issues.append('collector restarted')
volume=sum(v['orders'] for v in metas);trades=sum(v['trades'] for v in metas)
runs={}
for job in ['stock','wide','probe']:
    r=read(dst/(job+'.json'))
    if r['uniqueOrderEvents']!=volume or r['uniqueObservedTrades']!=trades:issues.append('count mismatch: '+job)
    if r['sequenceGaps'] or r['badPrecisionOrValue'] or r['unexpectedEditsIncludingWarmup']:issues.append('data issue: '+job)
    times=(dst/(job+'.time')).read_text()
    m=re.search(r'(\d+)\s+maximum resident set size',times)
    r['maxRssMiB']=round(int(m[1])/1048576,2) if m else None
    runs[job]=r
peak=max(secs,key=secs.get)
segments=sum(1 for t in all_minutes if t-60000 not in all_minutes)
out=dict(distinct_segments=segments,selected_minutes=sorted(selected),start_utc=stamp(start),end_exclusive_utc=stamp(stop),status='DATA_GAP' if issues else 'RECORDED_WINDOW',issues=issues[:30],
    matching_verdict='MISMATCH' if runs['probe']['engineOnlyPerPass'] or runs['probe']['feedOnlyOnSeededPerPass'] else 'INSUFFICIENT_OBSERVABILITY',
    requested_minutes=n,closed_minutes=len(minutes),missing=missing,duplicates=repeat,orders=volume,trade_messages=trades,
    active_order_markets=len(products),top_markets=products.most_common(8),peak_orders=secs[peak],peak_utc=stamp(peak),
    compressed_bytes=sum(v['bytes'] for v in metas),benchmarks=runs)
with (dst/'seconds.csv').open('w') as f:
    wr=csv.writer(f);wr.writerow(['utc','received_orders'])
    for t in sorted(secs):wr.writerow([stamp(t),secs[t]])
with (dst/'input.sha256').open('w') as f:
    for x in metas:f.write(x['sha256']+'  '+x['file']+'\n')
def describe(r):
    return f"{r['processedL3PerPass']:,} | {r['acceptedNewPerPass']:,} | {r['rejectedNewPerPass']:,} | {r['samePairPriceSizePerPass']:,} | {r['engineOnlyPerPass']:,} | {r['feedOnlyOnSeededPerPass']:,} | {r['wallSeconds']:.3f} | {r['ordersPerWallSecond']:,.0f} | {r['cpuCoresMean']:.2f} | {r['maxRssMiB']} | {r['gcMillis']}"
b=runs['probe']
report=f"""# Bitstamp public L3 replay | {n} minutes requested

From {stamp(start)} until {stamp(stop)} exclusive, using local arrival time. {len(minutes)} of {n} minutes were recorded. Transport status is {out['status']}. The comparison verdict is {out['matching_verdict']}.

The load consists of {segments} separate time segments. Only the selected minutes contribute orders and trades. Other raw files can supply book warmup or recovery. The clock interval includes gaps.

The archive contains {volume:,} published order changes and {trades:,} trade messages. {len(products)} markets had order activity. The busiest aligned second was {stamp(peak)} with {secs[peak]:,} order updates. Files total {out['compressed_bytes']/2**30:.3f} GiB compressed, excluding snapshots and warmup.

| Build | Processed L3 | Accepted placements | Rejected placements | Same IDs / price / quantity | Engine only | Feed only on seeded books | Wall s | L3/s | Mean cores | RSS MiB | GC ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Original | {describe(runs['stock'])} |
| Higher numeric limits | {describe(runs['wide'])} |
| Higher limits and experimental subtypes | {describe(b)} |

The Java benchmark reads each raw gzip once per build, checks SHA-256, converts exact decimals to integer ticks and lots, dispatches per market to eight workers and compares observed fills. It excludes HTTP, account checks, journals and snapshot download. Rates include warmup overhead. A one-minute batch duration does not measure live request latency.

The original core is {b['engine']}. The higher-limit build only changes maximum price and quantity. No account or monetary calculations use this build. The third run treats subtype 5 as post-only and zero-price subtype 2 as marketable IOC, two unverified hypotheses. Order changes and trade prints are observations. A delete cancels any live remainder. Simulated accounts by side cannot reproduce actual ownership or self-trade prevention. The report cannot certify exchange equivalence.

Markets seeded with a two-sided book numbered {b['seededMarkets']} of {b['markets']}. There were {b['unseededPerPass']:,} updates without a usable seed and {b['quarantinedPerPass']:,} received updates isolated while awaiting recovery. There were {b.get('snapshotReseeds',0)} snapshot reseeds. Missing source traffic cannot be counted or restored from snapshots. Independent final public snapshot checks matched on {b['snapshotMatches']} of {b['snapshotCompared']} comparable books. A partial run has no final snapshot. Check summary.json for exclusions and first differences.
"""
(dst/'report.md').write_text(report)
(dst/'summary.json').write_text(json.dumps(out,indent=2)+'\n')
print(out['status'],volume,trades,out['matching_verdict'])
