"""Select complete observed minutes, excluding partial shards and recorded transport faults."""
from pathlib import Path
from collections import Counter, defaultdict
import datetime as dt, json, time, sys
def read(p):return json.loads(Path(p).read_text())
def utc(t):return dt.datetime.fromtimestamp(t/1000,dt.timezone.utc).isoformat()
def save(path,data):
    tmp=Path(path+'.build');tmp.write_text(json.dumps(data,indent=2)+'\n');tmp.replace(path)
ages={}
for line in (Path('old-age.txt').read_text().splitlines() if Path('old-age.txt').exists() else []):
    file,records,late,maxlag=line.split()
    ages[file]=(int(records),int(late),int(maxlag))
plan=read('window.json')
begin=plan['start'];now=int(time.time()*1000)//60000*60000
parts=defaultdict(list)
for f in sorted(Path('minutes').glob('*.json')):
    x=read(f)
    if begin<=x['minute']<now:parts[x['minute']].append(x)
block=set()
for line in Path('capture.ndjson').read_text().splitlines():
    e=json.loads(line)
    if e['k'] in ('closed','socket_error','connection_error','boot','space_limit','buffer_limit','control','disk_error'):
        t=int(dt.datetime.fromisoformat(e['time'].replace('Z','+00:00')).timestamp()//60)*60000
        block.add(t);block.add(t+60000)
ok=[];reject=Counter();ranges=[];count=0;trades=0;raw=0
for t,ls in sorted(parts.items()):
    r=ls[0]
    if len(ls)!=1:reject['split']+=1
    elif len(r['seconds'])!=60 or min(r['seconds'])<1 or sum(r['seconds'])!=r['orders']:reject['empty_or_partial']+=1
    elif r['file'] in ages and ages[r['file']][0]!=r['orders']+r['trades']:reject['row_count']+=1
    elif r.get('late',ages.get(r['file'],(0,1))[1]):reject['exchange_age_over_5s']+=1
    elif t in block or r['gaps'] or r.get('unsubscribed',False):reject['transport']+=1
    elif not Path(r['file']).is_file() or Path(r['file']).stat().st_size!=r['bytes']:reject['file']+=1
    else:
        ok.append(t);count+=r['orders'];trades+=r['trades'];raw+=r['bytes']
        if not ranges or ranges[-1][1]!=t:ranges.append([t,t+60000])
        else:ranges[-1][1]+=60000
    if len(ok)==1440:break
r=dict(updated=utc(int(time.time()*1000)),target=1440,eligible=len(ok),orders=count,trades=trades,bytes=raw,
    distinctSegments=len(ranges),longestSegmentMinutes=max([(b-a)//60000 for a,b in ranges] or [0]),excluded=dict(reject),
    missingWallMinutes=max(0,(now-begin)//60000-len(parts)),first=utc(ok[0]) if ok else None,lastEnd=utc(ok[-1]+60000) if ok else None,
    rule='One closed file, 60 nonempty aggregate order seconds, no detected arrival age above 5s, order chain break or known connection failure in this minute or preceding disconnect minute. Does not prove venue completeness.')
if '--quiet' not in sys.argv:print(json.dumps(r))
save('coverage.json',r)
if len(ok)==1440 or '--test' in sys.argv:
    save('selection.json' if len(ok)==1440 else 'trial-selection.json',ok)
