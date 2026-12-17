import fs from 'node:fs';
import z from 'node:zlib';
import crypto from 'node:crypto';
import {setTimeout as sleep} from 'node:timers/promises';
import {finished} from 'node:stream/promises';
import {once} from 'node:events';
const wsUrl='wss://ws.bitstamp.net',base='https://www.bitstamp.net/api/v2/';
const markets=JSON.parse(fs.readFileSync('markets.json')).filter(x=>x.trading==='Enabled').map(x=>x.market_symbol);
if(!markets.length||!markets.every(x=>/^[a-z0-9_-]+$/.test(x)))throw Error('invalid markets');
for(const d of ['raw','snapshots','minutes'])fs.mkdirSync(d,{recursive:true});
function atomic(p,x){fs.writeFileSync(p+'.writing',JSON.stringify(x,null,2));fs.renameSync(p+'.writing',p)}
const history=(k,extra={})=>fs.appendFileSync('capture.ndjson',JSON.stringify({time:new Date(),k,...extra})+'\n');
const boot=Date.now(),run=String(boot),now=()=>Date.now(),ack=new Set(),sockets=new Map(),seq=new Map(),pending=new Set(),reseed=new Set();
let plan=fs.existsSync('window.json')?JSON.parse(fs.readFileSync('window.json')):null;
if(fs.existsSync('closed.json'))process.exit(0);
let stop=false,writer=null,orders=0,trades=0,gaps=0,reconnects=0,bytes=0;
function status(){atomic('status.json',{updated:new Date(),boot,pid:process.pid,plan,subscriptions:ack.size,expected:2*markets.length,orders,trades,gaps,reconnects,bytesFinished:bytes,liveMinute:writer?.stats,freeGiB:free()})}
function free(){const f=fs.statfsSync('.');return Math.floor(f.bavail*f.bsize/1073741824)}
function finish(w){
 const promise=(async()=>{w.gz.end();await finished(w.out);fs.renameSync(w.path+'.part',w.path);
 const size=fs.statSync(w.path).size;bytes+=size;
 atomic('minutes/'+w.name+'.json',{...w.stats,file:w.path,bytes:size,sha256:w.hash.digest('hex')})})();
 pending.add(promise);promise.then(()=>pending.delete(promise),e=>{history('disk_error',{error:String(e)});process.exit(1)});
}
function roll(t){
 const min=Math.floor(t/60000)*60000;
 if(writer?.stats.minute===min)return;
 if(writer)finish(writer);
 const name=min+'-'+run,path='raw/'+name+'.ndjson.gz',gz=z.createGzip({level:2}),out=fs.createWriteStream(path+'.part',{flags:'wx'}),hash=crypto.createHash('sha256');
 gz.on('data',b=>hash.update(b));gz.pipe(out);
 writer={name,path,gz,out,hash,stats:{minute:min,orders:0,trades:0,gaps:0,seconds:Array(60).fill(0),perMarket:{}}}
}
const epochNs=BigInt(boot)*1000000n-process.hrtime.bigint();
function write(raw){
 const t=now();roll(t);
 const x=JSON.parse(raw),s=writer.stats,k=x.event;
 if(k==='bts:subscription_succeeded'){ack.add(x.channel);return}
 if(k!=='trade'&&!k?.startsWith('order_')){history('control',{raw:raw.slice(0,500)});return}
 const m=x.channel.split('_').slice(2).join('_');
 if(k==='trade'){trades++;s.trades++}else{
   if(!x.event_id||seq.has(m)&&x.pre_event_id!==seq.get(m)){
    gaps++;s.gaps++;history('gap',{m,prev:seq.get(m),actual:x.pre_event_id,current:x.event_id});reseed.add(m)
   }
   seq.set(m,x.event_id);orders++;s.orders++;s.seconds[Math.floor(t/1000)%60]++;s.perMarket[m]=(s.perMarket[m]||0)+1;
 }
 writer.gz.write('['+(epochNs+process.hrtime.bigint())+','+raw+']\n');
 if(writer.gz.writableLength>128*1024*1024){history('buffer_limit');process.exit(2)}
}
async function group(j,batch){
 let backoff=1000;
 while(!stop){
  const w=new WebSocket(wsUrl);sockets.set(j,w);let last=now(),count=0;
  const watch=setInterval(()=>{if(now()-last>30000)w.close()},5000);
  const closed=new Promise(r=>w.onclose=e=>r(e.code));
  w.onerror=e=>history('socket_error',{j,error:e.message});
  w.onmessage=e=>{if(!stop&&sockets.get(j)===w){last=now();count++;write(e.data)}};
  try{
   await once(w,'open',{signal:AbortSignal.timeout(14000)});
   for(const m of batch)for(const p of ['live_orders_','live_trades_']){
    if(stop||w.readyState!==1)break;
    w.send(JSON.stringify({event:'bts:subscribe',data:{channel:p+m}}));await sleep(38)
   }
   const code=await closed;if(!stop)history('closed',{j,code,count})
  }catch(e){history('connection_error',{j,error:String(e)});w.close()}
  clearInterval(watch);sockets.delete(j);
  if(stop)return;
  for(const m of batch){ack.delete('live_orders_'+m);ack.delete('live_trades_'+m);reseed.add(m)}
  reconnects++;await sleep(backoff);backoff=count>100?1000:Math.min(30000,backoff*2)
 }
}
async function snapshot(tag,batch=markets){
 const id=now()+'-'+tag,path='snapshots/'+id+'.json.gz';let i=0;const result={id,started:now(),markets:{},errors:{}};
 await Promise.all(Array.from({length:10},async()=>{
  while(i<batch.length){
   const m=batch[i++];
   for(let n=0;n<2;n++){
    try{
     const r=await fetch(base+'order_book/'+m+'/?group=2',{signal:AbortSignal.timeout(9000)});
     if(!r.ok)throw Error('HTTP '+r.status);
     const x=await r.json();if(!x.microtimestamp||!(x.bids||x.asks))throw Error('missing snapshot');
     result.markets[m]=x;break;
    }catch(e){if(n)result.errors[m]=String(e);else await sleep(650)}
   }await sleep(130)
  }
 }));
 result.finished=now();fs.writeFileSync(path+'.part',z.gzipSync(JSON.stringify(result),{level:2}));fs.renameSync(path+'.part',path);
 history('snapshot',{id,count:Object.keys(result.markets).length,errors:result.errors});
}
history('boot',{run,markets:markets.length,url:wsUrl});roll(now());
for(let j=0;j<6;j++)group(j,markets.filter((m,i)=>i%6===j));
const heartbeat=setInterval(()=>{roll(now());status();if(free()<30){history('space_limit');process.exit(3)}},5000);
for(let n=0;n<50&&ack.size<markets.length*2;n++)await sleep(500);
history('subscription',{acks:ack.size});await snapshot(plan?'restart':'start');
if(!plan){
 const start=(Math.floor(now()/60000)+1)*60000;
 plan={start,end:start+86400000,startUTC:new Date(start),endUTC:new Date(start+86400000),markets,wsUrl,base,scope:'24h UTC wall-clock. Orders and trades by local receipt. Snapshot cut by exchange microtimestamp.'};atomic('window.json',plan)
}
status();let periodic=now()+1800000,repair=now()+30000;
while(now()<plan.end){
 if(now()>=periodic&&plan.end-now()>90000){await snapshot('periodic');periodic+=1800000}
 if(reseed.size&&now()>=repair&&ack.size===markets.length*2&&plan.end-now()>90000){
  const todo=[...reseed];reseed.clear();await snapshot('recovery',todo);repair=now()+30000
 }
 await sleep(500)
}
await snapshot('end');await sleep(3000);stop=true;clearInterval(heartbeat);
for(const w of sockets.values())w.close();
finish(writer);await Promise.all([...pending]);status();atomic('closed.json',{finished:new Date(),plan});history('complete');process.exit(0);
