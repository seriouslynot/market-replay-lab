import com.fredlin.trading.engine.MatchingEngine;
import com.sun.management.OperatingSystemMXBean;
import java.io.*;
import java.lang.management.ManagementFactory;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;

/** Compare physical workers while logical books, journals and input order stay fixed. */
public final class ItchWorkerTrial {
    enum Policy { ORIGINAL, STATIC, RESERVE }
    static final int BATCH = 4096, WIDTH = 44, FORCE = 8192;
    static final long SECOND = ItchWindowCache.SECOND;
    static final int[] ON = {0,60,180}, OFF = {300,540,540};
    record Route(int lane, int original, int candidate) {}
    record Fence(CountDownLatch done) {}
    static final class Block {
        final byte[] bytes = new byte[WIDTH * BATCH];
        final long[] ordinal = new long[BATCH];
        final int[] lane = new int[BATCH];
        int size;
    }
    final Policy policy;
    final Path dest, cache;
    final int window;
    final long start, finish;
    final ItchShadow[] lanes = new ItchShadow[16];
    final int[] original = new int[16], candidate = new int[16], laneFor = new int[65536];
    final Map<String, Route> routes = new HashMap<>();
    final Worker[] workers;
    final ItchBatchPool<Block> pool = new ItchBatchPool<>(ItchBatchPool.configured(), Block::new);
    final List<Map<String,Object>> transitions = new ArrayList<>();
    final OperatingSystemMXBean os = (OperatingSystemMXBean)ManagementFactory.getOperatingSystemMXBean();
    final Map<String,Object> report = new LinkedHashMap<>();
    long first, exclusive, expected, seedOrders, updates, seedCount;
    boolean reserve;
    volatile long timedStart;

    final class Worker implements Runnable {
        final ArrayBlockingQueue<Object> ready = new ArrayBlockingQueue<>(5 + pool.capacity);
        final ItchBatchPool<Block>.Port buffers = pool.new Port(4, Block::new);
        final Thread thread;
        volatile Throwable failure;
        Block writing;
        long rows, idleNs;
        int peakQueue;
        Worker(int id) {
            thread = Thread.ofPlatform().name("trial-"+id).daemon().start(this);
        }
        void check() throws IOException {
            if (failure != null) throw new IOException(thread.getName(), failure);
        }
        void append(ItchHistory.Feed f, int lane, long ordinal) throws Exception {
            if (writing == null) writing = buffers.acquire(this::check);
            int i=writing.size++;
            writing.lane[i]=lane;
            writing.ordinal[i]=ordinal;
            System.arraycopy(f.bytes,0,writing.bytes,i*WIDTH,WIDTH);
            if (writing.size==BATCH) flush();
        }
        void flush() {
            if (writing != null) { ready.add(writing); peakQueue=Math.max(peakQueue,ready.size()); writing=null; }
        }
        public void run() {
            try (var f = new ItchHistory.Feed(InputStream.nullInputStream())) {
                while (true) {
                    long since = System.nanoTime();
                    Object item = ready.take();
                    long awake = System.nanoTime();
                    if (item instanceof Block) idleNs += awake - Math.max(since, timedStart);
                    if (item == this) return;
                    if (item instanceof Fence fence) {
                        fence.done.countDown();
                        continue;
                    }
                    var block=(Block)item;
                    for (int i=0;i<block.size;i++) {
                        System.arraycopy(block.bytes,i*WIDTH,f.bytes,0,WIDTH);
                        lanes[block.lane[i]].acceptDayFrame(f,block.ordinal[i],true);
                    }
                    rows+=block.size;
                    block.size=0;
                    buffers.release(block);
                }
            } catch (Throwable e) { failure=e; }
        }
    }
    ItchWorkerTrial(Path cache, Path routing, Path dest, int window, Policy policy) throws IOException {
        this.cache=cache; this.dest=dest; this.window=window; this.policy=policy;
        start=ItchWindowCache.START[window]*SECOND;
        finish=start+600*SECOND;
        if (!Files.readString(cache.resolve("complete")).equals("846781990")) throw new IOException("Missing scan");
        var entry=Files.readAllLines(cache.resolve("index.csv")).get(window+1).split(",");
        if (!entry[0].equals(ItchWindowCache.LABEL[window])) throw new IOException("Window index");
        seedOrders=Long.parseLong(entry[3]); first=Long.parseLong(entry[4]);
        exclusive=Long.parseLong(entry[5]); expected=Long.parseLong(entry[6]);
        Arrays.fill(laneFor,-1);
        int next=8;
        for (String line : Files.readAllLines(routing)) {
            if (line.equals("symbol,original,candidate")) continue;
            var fields=line.split(",");
            int a=Integer.parseInt(fields[1]), b=Integer.parseInt(fields[2]);
            int lane=a==b?a:next++;
            if (a<0 || a>7 || b<0 || b>7 || lane>=16 || routes.putIfAbsent(fields[0],new Route(lane,a,b))!=null)
                throw new IOException("Invalid routing");
            original[lane]=a; candidate[lane]=b;
        }
        if (routes.size()!=12114 || next!=16) throw new IOException("Invalid symbol set");
        workers=new Worker[policy==Policy.RESERVE?9:8];
    }

    // All prior commands finish before a new thread can access any of the eight mobile lanes.
    void fence() throws Exception {
        var barrier=new Fence(new CountDownLatch(workers.length));
        for (Worker w : workers) { w.flush(); w.ready.add(barrier); }
        while (!barrier.done.await(100,TimeUnit.MILLISECONDS)) for (Worker w:workers) w.check();
        for (Worker w:workers) w.check();
    }
    void transfer(boolean active, long ordinal) throws Exception {
        long begin=System.nanoTime();
        fence();
        for (int i=8;i<16;i++) lanes[i].commitJournal();
        reserve=active;
        transitions.add(Map.of("enabled",active,"next_source_ordinal",ordinal,"barrier_ns",System.nanoTime()-begin));
    }
    void dispatch(ItchHistory.Feed f, long ordinal) throws Exception {
        int lane=laneFor[f.locate()];
        if (lane<0 || f.frameLength>WIDTH) throw new IOException("Unknown or oversized frame "+ordinal);
        int target=reserve && lane>=8 ? 8 : policy==Policy.STATIC ? candidate[lane] : original[lane];
        workers[target].append(f,lane,ordinal);
    }
    Map<String,Long> counts(boolean journal) {
        var totals=new TreeMap<String,Long>();
        for (var lane:lanes) (journal?lane.journalMetrics():lane.namedCounts()).forEach((k,v)->totals.merge(k,v,Long::sum));
        return totals;
    }
    static Map<String,Long> subtract(Map<String,Long> after, Map<String,Long> before) {
        after.replaceAll((key,value)->value-before.get(key));
        return after;
    }
    static long gcMs() {
        long ms=0;
        for (var bean:ManagementFactory.getGarbageCollectorMXBeans()) ms+=bean.getCollectionTime();
        return ms;
    }
    void seed(String label) throws Exception {
        try (var feed=new ItchHistory.Feed(Files.newInputStream(cache.resolve(label+".seed")))) {
            for (char type=feed.nextOrEof();type!=0;type=feed.nextOrEof()) {
                int locate=feed.locate();
                if (type=='R') laneFor[locate]=routes.get(feed.symbol()).lane();
                lanes[laneFor[locate]].acceptDayFrame(feed,first-1,false);
            }
        }
        long symbols=0;
        for (var lane:lanes) { seedCount+=lane.prepareDayWindow(); symbols+=lane.symbolCount(); }
        if (seedCount!=seedOrders || symbols!=routes.size()) throw new IOException("Seed mismatch");
    }
    void validate() throws IOException {
        for (var lane:lanes) {
            if (lane.firstFailure()!=null || lane.firstDifference()!=null)
                throw new IOException("Verification failed "+lane.firstFailure()+" "+lane.firstDifference());
        }
    }
    void measure() throws Exception {
        String label=ItchWindowCache.LABEL[window];
        long preparation=System.nanoTime();
        for (int i=0;i<lanes.length;i++) {
            lanes[i]=new ItchShadow(256,false,MatchingEngine::clearTerminalOrderHistory);
            lanes[i].attachJournal(dest.resolve("lane-"+i+".journal"),FORCE);
        }
        seed(label);
        for (int i=0;i<workers.length;i++) workers[i]=new Worker(i);
        try (var feed=new ItchHistory.Feed(Files.newInputStream(cache.resolve(label+".frames")))) {
            long ordinal=first;
            char type=feed.next();
            while (feed.time()<start) {
                if (ItchTradeExport.hasStateOrTape(type) || type=='H') dispatch(feed,ordinal);
                ordinal++; type=feed.next();
            }
            fence();
            for (var lane:lanes) lane.commitJournal();
            validate();
            var warm=counts(false);
            var seedJournal=counts(true);
            report.put("seed_orders",seedCount);
            report.put("warm_updates",warm.get("book_updates"));
            report.put("policy",policy.name());
            report.put("window",label);
            report.put("first_timed_ordinal",ordinal);
            pool.resetPeak();
            for (var worker:workers) {
                worker.buffers.resetMetrics();
                worker.rows=worker.idleNs=worker.peakQueue=0;
            }
            var sampling=System.getProperty("itch.shadow.sample");
            try (var profile=sampling==null?null:new jdk.jfr.Recording()) {
                if (profile!=null) {
                    profile.enable("jdk.ObjectAllocationSample").withStackTrace().with("throttle","100/s");
                    profile.start();
                }
                var threadBean = ManagementFactory.getPlatformMXBean(com.sun.management.ThreadMXBean.class);
                long[] ids = Arrays.stream(workers).mapToLong(w -> w.thread.threadId()).toArray();
                boolean trackBytes = threadBean != null && threadBean.isThreadAllocatedMemorySupported()
                        && threadBean.isThreadAllocatedMemoryEnabled();
                long allocated = trackBytes ? Arrays.stream(threadBean.getThreadAllocatedBytes(ids)).sum() : 0;
                long oldGC=gcMs(), oldCpu=os.getProcessCpuTime(), begin=System.nanoTime();
                timedStart=begin;
                report.put("preparation_ns",begin-preparation);
                while (type!=0) {
                    long t=feed.time();
                    if (t<start || t>=finish) throw new IOException("Invalid source time");
                    if (policy==Policy.RESERVE) {
                        boolean use=t>=start+ON[window]*SECOND && t<start+OFF[window]*SECOND;
                        if (reserve!=use) transfer(use,ordinal);
                    }
                    if (ItchHistory.isBookUpdate(type)) updates++;
                    if (ItchTradeExport.hasStateOrTape(type) || type=='H') dispatch(feed,ordinal);
                    ordinal++; type=feed.nextOrEof();
                }
                long dispatched=System.nanoTime();
                fence();
                for (var lane:lanes) lane.commitJournal();
                long elapsed=System.nanoTime()-begin;
                report.put("wall_ns",elapsed);
                report.put("cpu_ns",os.getProcessCpuTime()-oldCpu);
                report.put("gc_ms",gcMs()-oldGC);
                if (trackBytes) report.put("worker_allocated_bytes",
                        Arrays.stream(threadBean.getThreadAllocatedBytes(ids)).sum()-allocated);
                report.put("updates_per_s",updates*1e9/elapsed);
                report.put("tail_ns",elapsed-(dispatched-begin));
                report.put("shared_batches",pool.capacity);
                report.put("peak_shared_batches",pool.peak());
                pool.resetPeak();
                if (profile!=null) { profile.stop(); profile.dump(Path.of(sampling)); }
            }
            report.put("timed_journal",subtract(counts(true),seedJournal));
            var timed=subtract(counts(false),warm);
            report.put("timed",timed);
            report.put("transfers",transitions);
            var loads=new ArrayList<Map<String,Long>>();
            for (var w:workers) loads.add(Map.of("frames",w.rows,"wait_ns",w.buffers.waitNs,
                    "loans",w.buffers.loans,"stalls",w.buffers.stalls,"peak_queued_batches",(long)w.peakQueue,
                    "wait_for_input_ns",w.idleNs));
            report.put("workers",loads);
            if (updates!=expected || ordinal!=exclusive || updates!=timed.get("book_updates")
                    || timed.get("compared")==0 || !timed.get("pass").equals(timed.get("compared"))
                    || (policy==Policy.RESERVE && (transitions.size()!=2 || workers[8].rows==0)))
                throw new IOException("Incomplete measurement "+report);
            validate();
        }
        for (var lane:lanes) { lane.finishDayBooks(); lane.commitJournal(); }
        validate();
        var all=counts(false);
        if (all.get("books_matched")+all.get("books_uncomparable")!=routes.size()) throw new IOException("Book checks incomplete");
        report.put("ending_checked",all.get("books_matched"));
        report.put("ending_excluded",all.get("books_uncomparable"));
        report.put("lane_records",Arrays.stream(lanes).map(x->x.journalMetrics().get("records")).toList());
    }
    void run() throws Exception {
        Files.createDirectory(dest);
        try { measure(); }
        finally {
            for (var w:workers) if (w!=null) w.thread.interrupt();
            for (var w:workers) if (w!=null) w.thread.join();
            for (var lane:lanes) if (lane!=null) lane.closeJournal();
        }
        report.put("status","PASS");
        Files.writeString(dest.resolve("report.json"),ItchShadow.json(report)+"\n");
        System.out.println(report.get("window")+" "+policy+" "+report.get("updates_per_s")+" updates/s");
    }
    public static void main(String[] args) throws Exception {
        new ItchWorkerTrial(Path.of(args[0]),Path.of(args[1]),Path.of(args[2]),Integer.parseInt(args[3]),Policy.valueOf(args[4])).run();
    }
}
