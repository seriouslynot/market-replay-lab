package com.fredlin.trading.engine;
import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.zip.GZIPInputStream;
import java.security.MessageDigest;
import java.lang.management.ManagementFactory;
import tools.jackson.databind.*;
import tools.jackson.databind.json.JsonMapper;

/** Offline Bitstamp L3 benchmark. Only create messages produce new engine instructions.
 * The public book consumes observations independently. No trade or resulting size is
 * submitted as a new instruction. One worker owns each market for an entire pass. */
public final class L3Day {
    static final JsonMapper JSON = new JsonMapper();
    static final int N=8;
    static final ExecutorService pool=Executors.newFixedThreadPool(N);
    static final boolean probe=Boolean.getBoolean("probe");
    static final NavigableSet<Long> selected=new TreeSet<>();
    static boolean inScope(long t){return selected.isEmpty()?t>=start&&t<end:selected.contains(t);}
    static long start, end, holdout, badFiles, decoded, observedTrades, skippedPrecision, streamGaps;
    static String firstError;
    static final Map<String,Market> markets=new LinkedHashMap<>();
    static final Map<String,String> seq=new HashMap<>();
    static JsonNode json(Path p)throws IOException{
        try(InputStream f=Files.newInputStream(p); InputStream in=p.toString().endsWith(".gz")?new GZIPInputStream(f):f){return JSON.readTree(in);}
    }
    static List<Path> files(String dir,String suffix)throws IOException{
        try(var s=Files.list(Path.of(dir))){return s.filter(x->x.toString().endsWith(suffix)).sorted().toList();}
    }
    static long units(String s,int scale){
        if(s==null||s.isEmpty())throw new NumberFormatException();
        int point=s.indexOf('.'),dec=point<0?0:s.length()-point-1;
        if(dec>scale)return new java.math.BigDecimal(s).movePointRight(scale).longValueExact();
        long v=0;
        for(int j=0;j<s.length();j++){
            if(j==point)continue;
            int d=s.charAt(j)-48;
            if(d<0||d>9)throw new NumberFormatException(s);
            v=Math.addExact(Math.multiplyExact(v,10),d);
        }
        for(int j=dec;j<scale;j++)v=Math.multiplyExact(v,10);
        return v;
    }
    record Row(long time,long src,int kind,long id,long price,long size,int side,int subtype,long sell){}
    record Level(int side,long price,long size){}
    record Fill(long buy,long sell,long price,long size){}
    static final class Market {
        final String name;
        final int px,qty,worker;
        long seedTime,refTime,gapAt=Long.MAX_VALUE;
        final Map<Long,Level> seed=new LinkedHashMap<>(),ref=new HashMap<>();
        final List<Row> updates=new ArrayList<>();
        final NavigableMap<Long,Path> anchors=new TreeMap<>();
        final ArrayDeque<Long> breaks=new ArrayDeque<>();
        Market(String n,int p,int q,int w){name=n;px=p;qty=q;worker=w;}
        void snapshot(JsonNode b,boolean initial){
            if(b==null||!b.has("bids")||!b.has("asks"))return;
            var dst=initial?seed:ref;
            try{
                for(int side=0;side<2;side++)for(JsonNode x:b.get(side==0?"bids":"asks")){
                    if(dst.put(Long.parseLong(x.get(2).asString()),new Level(side,units(x.get(0).asString(),px),units(x.get(1).asString(),qty)))!=null)throw new IllegalStateException("Duplicate seed ID");
                }
                long us=Long.parseLong(b.get("microtimestamp").asString());
                if(initial)seedTime=us;else refTime=us;
            }catch(ArithmeticException|NumberFormatException e){dst.clear();skippedPrecision++;}
        }
    }
    static final class Book {
        final Market m;
        MatchingEngine engine;
        final Map<Long,Level> visible=new HashMap<>();
        final Map<Long,Long> local=new HashMap<>(),external=new HashMap<>();
        final Map<Fill,Integer> pending=new HashMap<>();
        String firstMismatch;
        long assumedPostOnly,assumedMarket,beforeFills,beforeJoins,beforeObserved;
        boolean saved;
        void checkpoint(){if(!saved){saved=true;beforeFills=engineFills;beforeJoins=comparisons;beforeObserved=tradeRows;}}
        long input,processed,creates,cancels,changes,tradeRows,comparisons,missingEdits,unseeded,
             rejected,seedRejected,noLive,engineFills,extraTrades,missedTrades,refDiff=-1,refCount,quarantined;
        boolean measuring,checked;
        long last,blockedUntil,recoveries,quarantinedTrades,missingSeedTrades;
        Path anchor;
        void onGap(long time){
            var a=m.anchors.ceilingEntry(time);
            blockedUntil=a==null?Long.MAX_VALUE:a.getKey();anchor=a==null?null:a.getValue();
            flush();
        }
        void restore(){
            var tmp=new Market(m.name,m.px,m.qty,m.worker);
            try{tmp.snapshot(anchorRows(anchor).get(m.name),true);}
            catch(IOException e){throw new UncheckedIOException(e);}
            if(tmp.seedTime!=blockedUntil)throw new IllegalStateException("Snapshot identity mismatch");
            boolean measuringBefore=measuring;measuring=false;
            engine=new MatchingEngine(m.name);
            visible.clear();local.clear();external.clear();last=0;
            for(var e:tmp.seed.entrySet()){
                visible.put(e.getKey(),e.getValue());place(e.getKey(),e.getValue());
            }
            measuring=measuringBefore;recoveries++;blockedUntil=0;
        }
        Book(Market m){
            this.m=m;engine=new MatchingEngine(m.name);
            for(var e:m.seed.entrySet()){
                visible.put(e.getKey(),e.getValue());
                place(e.getKey(),e.getValue());
            }
        }
        void place(long id,Level o){place(id,o,-1);}
        void place(long id,Level o,int subtype){
            var side=o.side==0?Side.BUY:Side.SELL;
            String client=o.side==0?"buy":"sell";
            // Experimental hypotheses only. Never inspect a future execution or cancellation.
            if(probe&&subtype==5){
                boolean wouldTake=o.side==0?engine.bestAsk().orElse(Long.MAX_VALUE)<=o.price:engine.bestBid().orElse(0)>=o.price;
                if(wouldTake){if(measuring)assumedPostOnly++;return;}
            }
            boolean market=probe&&subtype==2&&o.price==0;
            if(market&&measuring)assumedMarket++;
            var result=engine.place(market?NewOrder.ioc(client,m.name,side,o.side==0?EngineLimits.MAX_PRICE:1,o.size):
                    NewOrder.limit(client,m.name,side,o.price,o.size));
            var item=result.order();
            if(!result.accepted()){if(measuring)rejected++;else seedRejected++;return;}
            if(measuring)creates++;
            local.put(id,item.orderId());external.put(item.orderId(),id);
            for(var tr:result.trades()){
                if(measuring){
                    engineFills++;
                    note(new Fill(external.get(tr.buyOrderId()),external.get(tr.sellOrderId()),tr.price(),tr.quantity()),1);
                }
            }
        }
        void note(Fill k,int by){
            int v=pending.getOrDefault(k,0);
            if(v*by<0)comparisons++;
            if(v+by==0)pending.remove(k);else pending.put(k,v+by);
        }
        void flush(){
            for(var e:pending.entrySet()){
                if(e.getValue()>0)extraTrades+=e.getValue();else missedTrades-=e.getValue();
                if(firstMismatch==null)firstMismatch=(e.getValue()>0?"engine_only ":"feed_only ")+e.getKey();
            }
            pending.clear();
        }
        void compare(){
            checked=true;
            if(m.refTime==0||m.seedTime==0||m.refTime<=m.seedTime||blockedUntil>0||last==0)return;
            refCount=m.ref.size();refDiff=0;
            for(var e:m.ref.entrySet())if(!e.getValue().equals(visible.get(e.getKey())))refDiff++;
            for(var k:visible.keySet())if(!m.ref.containsKey(k))refDiff++;
        }
        void apply(Row r){
            if(r.time>=holdout)checkpoint();
            measuring=inScope(r.time);
            if(measuring){if(r.kind==3)tradeRows++;else input++;}
            if(m.seedTime==0){if(measuring&&r.kind!=3)unseeded++;else if(measuring)missingSeedTrades++;return;}
            if(r.src<=m.seedTime)return;
            if(!checked&&m.refTime>0&&r.src>m.refTime&&r.kind!=3)compare();
            while(!m.breaks.isEmpty()&&r.src>=m.breaks.peekFirst())onGap(m.breaks.removeFirst());
            if(blockedUntil>0){
                if(r.src<=blockedUntil){if(measuring&&r.kind!=3)quarantined++;else if(measuring)quarantinedTrades++;return;}
                restore();
            }
            if(r.kind==3){if(measuring)note(new Fill(r.id,r.sell,r.price,r.size),-1);return;}
            if(measuring)processed++;
            last=r.src;
            if(r.kind==0){
                Level o=new Level(r.side,r.price,r.size);
                if(visible.put(r.id,o)!=null)missingEdits++;
                place(r.id,o,r.subtype);
            }else if(r.kind==1){
                if(visible.put(r.id,new Level(r.side,r.price,r.size))==null)missingEdits++;
                if(measuring)changes++;
                // A public partial fill is an output. Re-applying it would double debit the maker.
            }else{
                if(visible.remove(r.id)==null)missingEdits++;
                Long e=local.remove(r.id);
                if(e!=null){
                    external.remove(e);
                    if(engine.cancel(e,r.side==0?"buy":"sell").cancelled()){if(measuring)cancels++;}
                    else if(measuring)noLive++;
                }
            }
            if((engine.lastSequence()&2047)==0)engine.clearTerminalOrderHistory();
        }
    }
    static final LinkedHashMap<Path,JsonNode> anchorsCache=new LinkedHashMap<>();
    static synchronized JsonNode anchorRows(Path file)throws IOException{
        var b=anchorsCache.get(file);
        if(b==null){
            b=json(file).get("markets");anchorsCache.put(file,b);
            if(anchorsCache.size()>6)anchorsCache.pollFirstEntry();
        }
        return b;
    }
    static void indexAnchors()throws IOException{
        for(Path file:files("snapshots",".json.gz")){
            String name=file.getFileName().toString();
            if(name.contains("-end.")||name.contains("-start."))continue;
            if(Long.parseLong(name.split("-")[0])>=end)continue;
            var b=anchorRows(file);
            for(var m:markets.values()){
                var x=b.get(m.name);
                if(x==null||!x.has("bids")||!x.has("asks"))continue;
                long us=Long.parseLong(x.get("microtimestamp").asString());
                if(us<end*1000)m.anchors.put(us,file);
            }
        }
    }
    static void decode(Path index)throws Exception{
        var info=json(index);Path p=Path.of(info.get("file").asString());
        var digest=MessageDigest.getInstance("SHA-256");
        long n=0,fills=0;
        try(var raw=new java.security.DigestInputStream(Files.newInputStream(p),digest);
            var f=new BufferedReader(new InputStreamReader(new GZIPInputStream(raw,262144)),262144)){
            String l;
            while((l=f.readLine())!=null){
                int comma=l.indexOf(',');
                long t=info.get("minute").asLong(); // Receipt bucket from collector wall time, independent of monotonic clock drift.
                var x=JSON.readTree(l.substring(comma+1,l.length()-1));
                var d=x.get("data");
                String channel=x.get("channel").asString(),name=channel.substring(12);
                Market m=markets.get(name);
                int kind=switch(x.get("event").asString()){
                    case "order_created"->0;case "order_changed"->1;case "order_deleted"->2;case "trade"->3;default->throw new IOException("unknown event");};
                long src=Long.parseLong(d.get("microtimestamp").asString());
                if(kind!=3){
                    n++;String prior=seq.put(name,x.get("event_id").asString());
                    if(prior!=null&&!prior.equals(x.path("pre_event_id").asString(""))){
                        m.gapAt=Math.min(m.gapAt,src);m.breaks.add(src);streamGaps++;
                    }
                    if(inScope(t))decoded++;
                }else{fills++;if(inScope(t))observedTrades++;}
                try{
                    long price=units(d.path("price_str").asString(""),m.px),size=units(d.get("amount_str").asString(),m.qty);
                    long id=kind==3?d.get("buy_order_id").asLong():Long.parseLong(d.get("id_str").asString());
                    m.updates.add(new Row(t,src,kind,id,price,size,kind==3?-1:d.get("order_type").asInt(),d.path("order_subtype").asInt(-1),kind==3?d.get("sell_order_id").asLong():0));
                }catch(ArithmeticException|NumberFormatException e){
                    if(firstError==null)firstError=p+" "+name+" "+l;
                    skippedPrecision++;m.gapAt=Math.min(m.gapAt,src);m.breaks.add(src);
                }
            }
        }
        if(!HexFormat.of().formatHex(digest.digest()).equals(info.get("sha256").asString())||n!=info.get("orders").asLong()||fills!=info.get("trades").asLong())throw new IOException("capture integrity "+p);
    }
    static long elapsedWork,workersNs,commands,loadNs,seedNs,selectedNs;
    static final List<Double> runSeconds=new ArrayList<>();
    static List<Book> books;
    static void seed(){
        long t=System.nanoTime();books=markets.values().stream().map(Book::new).toList();seedNs+=System.nanoTime()-t;
    }
    static void dispatch()throws Exception{
        long t=System.nanoTime();
        var futures=new ArrayList<Future<Long>>();
        for(int j=0;j<N;j++){
            final int w=j;
            futures.add(pool.submit(()->{
                long rows=0;
                for(Book b:books)if(b.m.worker==w){
                    for(Row r:b.m.updates)b.apply(r);
                    rows+=b.m.updates.size();
                }
                return rows;
            }));
        }
        for(var f:futures)commands+=f.get();
        long ns=System.nanoTime()-t;workersNs+=ns;runSeconds.add(ns/1e9);
    }
    static long cpu(){return ((com.sun.management.OperatingSystemMXBean)ManagementFactory.getOperatingSystemMXBean()).getProcessCpuTime();}
    static long gc(){return ManagementFactory.getGarbageCollectorMXBeans().stream().mapToLong(x->x.getCollectionTime()).sum();}
    static long total(java.util.function.ToLongFunction<Book> f){return books.stream().mapToLong(f).sum();}
    static void run(String[] args)throws Exception{
        int minutes=Integer.parseInt(args[0]),repeat=Integer.parseInt(args[1]);
        String out=args[2];boolean day=minutes==1440;
        if(repeat>1&&minutes>10)throw new IllegalArgumentException("Only short in-memory trials may repeat");
        JsonNode plan=json(Path.of("window.json"));start=plan.get("start").asLong();
        holdout=start+240000;
        end=start+60000L*minutes;
        String selection=System.getProperty("selection");
        if(selection!=null){
            for(var m:json(Path.of(selection)))selected.add(m.asLong());
            if(selected.size()!=minutes)throw new IOException("Wrong number of selected minutes");
            end=selected.last()+60000L;
        }
        if(day&&!Files.exists(Path.of("closed.json")))throw new IOException("capture still running");
        var data=files("minutes",".json");var heads=files("snapshots","-start.json.gz");
        var tails=files("snapshots","-end.json.gz");
        JsonNode opening=json(heads.getFirst()).get("markets");
        JsonNode closing=day&&!tails.isEmpty()?json(tails.getLast()).get("markets"):null;
        if(!day&&System.getProperty("reference")!=null)closing=json(Path.of(System.getProperty("reference"))).get("markets");
        int ordinal=0;
        for(var x:json(Path.of("markets.json")))if(x.get("trading").asString().equals("Enabled")){
            String name=x.get("market_symbol").asString();Market m=new Market(name,x.get("counter_decimals").asInt(),x.get("base_decimals").asInt(),ordinal++%N);
            m.snapshot(opening.get(name),true);
            if(closing!=null)m.snapshot(closing.get(name),false);
            markets.put(name,m);
        }
        indexAnchors();
        Set<Long> seen=new HashSet<>();
        long t0=System.nanoTime(),cpu0=cpu(),gc0=gc();int chunks=0;
        if(repeat==1)seed();
        for(Path file:data){
            long t=Long.parseLong(file.getFileName().toString().split("-")[0]);
            if(!day&&t>=end)break;
            if(inScope(t)&&!seen.add(t))badFiles++;
            long before=System.nanoTime();decode(file);loadNs+=System.nanoTime()-before;
            if(repeat>1&&streamGaps+skippedPrecision>0)throw new IllegalStateException("Cannot repeat a discontinuous tape");
            if(repeat==1){
                dispatch();
                if(inScope(t))selectedNs+=System.nanoTime()-before;
                for(Market m:markets.values())m.updates.clear();
            }
            if(++chunks%15==0)System.out.printf(Locale.ROOT,"chunks=%d orders=%d trades=%d elapsed=%.2fs%n",chunks,decoded,observedTrades,(System.nanoTime()-t0)/1e9);
        }
        if(!selected.isEmpty()&&!seen.equals(selected))throw new IOException("Missing selected inputs");
        if(repeat>1){
            if(seen.size()!=minutes)throw new IllegalStateException("insufficient closed minutes");
            for(int pass=0;pass<repeat;pass++){
                seed();dispatch();
                if((pass+1)%20==0)System.out.println("pass="+(pass+1)+" events="+commands);
            }
        }
        for(Book b:books){b.checkpoint();b.flush();if(closing!=null&&!b.checked)b.compare();}
        elapsedWork=System.nanoTime()-t0;
        Map<String,Object> r=new LinkedHashMap<>();
        r.put("mode",!selected.isEmpty()?"ACCUMULATED_DISTINCT_MINUTES":repeat>1?"REPEATED_REAL_SLICE_NOT_24H_CAPTURE":day?"FULL_CAPTURE":"PARTIAL_CAPTURE");
        r.put("startUtc",java.time.Instant.ofEpochMilli(start).toString());r.put("untilUtcExclusive",java.time.Instant.ofEpochMilli(end).toString());
        r.put("engine",Files.readString(Path.of("engine-revision.txt")).trim());r.put("priceCap",EngineLimits.MAX_PRICE);r.put("quantityCap",EngineLimits.MAX_QUANTITY);
        r.put("experimentalSubtypeAssumptions",probe);
        r.put("hypotheticalPostOnlySkips",total(b->b.assumedPostOnly));r.put("hypotheticalMarketIoc",total(b->b.assumedMarket));
        r.put("workers",N);r.put("markets",markets.size());r.put("seededMarkets",markets.values().stream().filter(m->m.seedTime!=0).count());
        r.put("requestedMinutes",minutes);r.put("closedMinutes",seen.size());r.put("duplicateMinutes",badFiles);r.put("passes",repeat);r.put("uniqueOrderEvents",decoded);r.put("uniqueObservedTrades",observedTrades);
        r.put("processedL3PerPass",total(b->b.processed));r.put("replayedL3",total(b->b.processed)*repeat);
        r.put("unseededPerPass",total(b->b.unseeded));r.put("quarantinedPerPass",total(b->b.quarantined));r.put("sequenceGaps",streamGaps);
        r.put("snapshotReseeds",total(b->b.recoveries));r.put("marketsStillQuarantined",total(b->b.blockedUntil>0?1:0));
        r.put("unseededTrades",total(b->b.missingSeedTrades));r.put("quarantinedTrades",total(b->b.quarantinedTrades));
        r.put("badPrecisionOrValue",skippedPrecision);r.put("firstUnsupported",firstError);r.put("unexpectedEditsIncludingWarmup",total(b->b.missingEdits));
        r.put("acceptedNewPerPass",total(b->b.creates));r.put("rejectedNewPerPass",total(b->b.rejected));r.put("seedOrWarmupRejects",total(b->b.seedRejected));
        r.put("cancelledPerPass",total(b->b.cancels));r.put("alreadyTerminalAtDelete",total(b->b.noLive));r.put("observedChangesPerPass",total(b->b.changes));
        r.put("engineFillsPerPass",total(b->b.engineFills));r.put("samePairPriceSizePerPass",total(b->b.comparisons));r.put("engineOnlyPerPass",total(b->b.extraTrades));r.put("feedOnlyOnSeededPerPass",total(b->b.missedTrades));
        r.put("afterFirstFourMinutesObserved",total(b->b.tradeRows-b.beforeObserved));
        r.put("afterFirstFourMinutesEngineFills",total(b->b.engineFills-b.beforeFills));
        r.put("afterFirstFourMinutesNewJoins",total(b->b.comparisons-b.beforeJoins));
        r.put("exampleDifferences",books.stream().filter(b->b.firstMismatch!=null).limit(6).map(b->b.m.name+" "+b.firstMismatch).toList());
        r.put("excludedNoTwoSidedSeed",markets.values().stream().filter(m->m.seedTime==0).map(m->m.name).toList());
        r.put("marketsWithGaps",markets.values().stream().filter(m->m.gapAt<Long.MAX_VALUE).map(m->m.name).toList());
        r.put("snapshotCompared",total(b->b.refDiff>=0&&b.last>0?1:0));r.put("snapshotMatches",total(b->b.refDiff==0&&b.last>0?1:0));r.put("differentSnapshotOrders",total(b->Math.max(b.refDiff,0)));
        r.put("wallSeconds",elapsedWork/1e9);r.put("selectedFileWallSeconds",selectedNs/1e9);r.put("ioDecodeSeconds",loadNs/1e9);r.put("seedSeconds",seedNs/1e9);r.put("workerWallSeconds",workersNs/1e9);
        r.put("includingWarmupRows",commands);r.put("ordersPerWallSecond",total(b->b.processed)*repeat*1e9/elapsedWork);
        r.put("cpuCoresMean",(cpu()-cpu0)/(double)elapsedWork);r.put("gcMillis",gc()-gc0);
        Collections.sort(runSeconds);r.put("maxDispatchSeconds",runSeconds.getLast());
        r.put("p99DispatchSeconds",runSeconds.get((int)Math.ceil(runSeconds.size()*0.99)-1));
        r.put("notes","Terminal history cleared every 2048 commands. Place = observed creation, delete = cancel if live. Changes and trades are observations. Fixed-point scale per product. Fills joined as a multiset by market, both IDs, price and size. No account admission, HTTP, funds, WAL or priority proof. Only final pass outcome counts. Time includes startup seed and pre-roll, wall throughput counts processed in-window L3 only.");
        Files.writeString(Path.of(out),JSON.writerWithDefaultPrettyPrinter().writeValueAsString(r)+"\n");
        System.out.println("done "+out+" "+r.get("ordersPerWallSecond"));
    }
    public static void main(String[] args)throws Exception{try{run(args);}finally{pool.shutdownNow();}}
}
