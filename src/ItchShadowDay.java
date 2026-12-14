import com.fredlin.trading.engine.MatchingEngine;

import java.io.BufferedInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.lang.management.ManagementFactory;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.PriorityQueue;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.zip.GZIPInputStream;

/** Dispatches the complete ITCH session to independent, single-writer matching cores by stock locate. */
public final class ItchShadowDay {
    private static final int ROW_BYTES = 44;
    private static final int BATCH_ROWS = 4096;
    private static final int BATCHES_PER_WORKER = 4;
    private static final long SECOND = 1_000_000_000L;

    private record Config(Path archive, Path output, String revision, int workers, int terminalBudget,
                          String decoder, int decoderThreads, Long until, Path weights, boolean adaptiveCache) {
        static Config parse(String[] args) {
            if (args.length < 5 || args.length > 8 || args.length == 6) throw new IllegalArgumentException(
                    "Usage: ItchShadowDay archive.gz output-dir engine-revision matching-workers terminal-budget "
                            + "[rapidgzip decoder-threads [until-et]]");
            int workers = Integer.parseInt(args[3]);
            int terminalBudget = Integer.parseInt(args[4]);
            int threads = args.length >= 7 ? Integer.parseInt(args[6]) : 0;
            if (workers <= 0 || workers > 32 || terminalBudget <= 0 || (args.length >= 7 && threads <= 0)) {
                throw new IllegalArgumentException("Use 1-32 matching workers and positive terminal and decoder budgets");
            }
            return new Config(Path.of(args[0]), Path.of(args[1]), args[2], workers, terminalBudget,
                    args.length >= 7 && !args[5].equals("native") ? args[5] : null, threads,
                    args.length == 8 ? LocalTime.parse(args[7]).toNanoOfDay() : null,
                    System.getProperty("itch.shadow.weightFile") == null ? null
                            : Path.of(System.getProperty("itch.shadow.weightFile")),
                    Boolean.getBoolean("itch.shadow.adaptiveCache"));
        }
    }

    private static final class Batch {
        final byte[] wire = new byte[ROW_BYTES * BATCH_ROWS];
        final long[] ordinals = new long[BATCH_ROWS];
        int size;

        void append(ItchHistory.Feed feed, long ordinal) {
            System.arraycopy(feed.bytes, 0, wire, size * ROW_BYTES, ROW_BYTES);
            ordinals[size++] = ordinal;
        }
    }

    private static final Batch END = new Batch();
    private static final Batch SEED = new Batch();

    private static final class Worker implements Runnable {
        final ItchShadow shadow;
        final ItchReplayTiming timing;
        final ItchReplayTiming.Completions completions;
        final CountDownLatch seeded = new CountDownLatch(1);
        final ArrayBlockingQueue<Batch> ready = new ArrayBlockingQueue<>(BATCHES_PER_WORKER);
        final ArrayBlockingQueue<Batch> free = new ArrayBlockingQueue<>(BATCHES_PER_WORKER);
        final Thread thread;
        Batch active;
        volatile Throwable error;
        int maxQueued;
        long backpressureNs;
        long initialLiveOrders;

        Worker(int id, int terminalBudget, boolean adaptiveCache, ItchReplayTiming timing,
               Path journalPath, int journalBatch) throws IOException {
            shadow = new ItchShadow(terminalBudget, adaptiveCache, MatchingEngine::clearTerminalOrderHistory);
            if (journalPath != null) shadow.attachJournal(journalPath, journalBatch);
            this.timing = timing;
            this.completions = timing == null ? null : timing.workers[id];
            for (int index = 0; index < BATCHES_PER_WORKER; index++) free.add(new Batch());
            active = free.remove();
            thread = Thread.ofPlatform().daemon().name("itch-shadow-" + id).start(this);
        }

        @Override public void run() {
            try (var frame = new ItchHistory.Feed(InputStream.nullInputStream())) {
                boolean measured = timing == null;
                while (true) {
                    Batch batch = ready.take();
                    if (batch == END) break;
                    if (batch == SEED) {
                        initialLiveOrders = shadow.prepareDayWindow();
                        measured = true;
                        seeded.countDown();
                        continue;
                    }
                    for (int row = 0; row < batch.size; row++) {
                        System.arraycopy(batch.wire, row * ROW_BYTES, frame.bytes, 0, ROW_BYTES);
                        shadow.acceptDayFrame(frame, batch.ordinals[row], measured);
                        if (measured && timing != null && ItchHistory.isBookUpdate((char) frame.bytes[0])) {
                            completions.record(frame.time() - timing.start, System.nanoTime() - timing.epoch);
                        }
                    }
                    batch.size = 0;
                    free.add(batch);
                }
                shadow.finishDayBooks();
                shadow.commitJournal();
            } catch (Throwable failure) {
                error = failure;
            } finally {
                try { shadow.closeJournal(); }
                catch (IOException closeError) {
                    if (error == null) error = closeError;
                    else error.addSuppressed(closeError);
                }
            }
        }

        void append(ItchHistory.Feed frame, long ordinal) throws IOException, InterruptedException {
            if (active == null) active = acquire();
            active.append(frame, ordinal);
            if (active.size == BATCH_ROWS) sendActive();
        }

        private Batch acquire() throws IOException, InterruptedException {
            Batch available = free.poll();
            if (available != null) return available;
            long start = System.nanoTime();
            do {
                check();
                available = free.poll(100, TimeUnit.MILLISECONDS);
            } while (available == null);
            backpressureNs += System.nanoTime() - start;
            return available;
        }

        private void sendActive() {
            ready.add(active);
            active = null;
            maxQueued = Math.max(maxQueued, ready.size());
        }

        void flush() {
            if (active != null && active.size != 0) sendActive();
        }

        void signal(Batch signal) throws IOException, InterruptedException {
            flush();
            while (!ready.offer(signal, 100, TimeUnit.MILLISECONDS)) check();
        }

        void check() throws IOException {
            if (error != null) throw new IOException(thread.getName() + " failed: " + error, error);
        }
    }

    private final Config config;
    private final int journalBatch = Integer.getInteger("itch.shadow.journalBatch", 0);
    private final ItchReplayTiming timing;
    private final List<Worker> workers = new ArrayList<>();
    private final long[] seconds = new long[86_400];
    private final long[] sourceMessageCounts = new long[128];
    private final int[] routes = new int[65_536];
    private final ItchTradeExport.Session session = new ItchTradeExport.Session();
    private long inputUpdates, warmUpdates, lastTime, sampledUsedHeap;
    private boolean complete;
    private String failure;

    private ItchShadowDay(Config config) {
        this.config = config;
        String start = System.getProperty("itch.shadow.startEt");
        if (start != null && config.until == null) {
            throw new IllegalArgumentException("A paced start requires an exclusive end time");
        }
        if (journalBatch < 0 || (journalBatch > 0 && start != null)) {
            throw new IllegalArgumentException("Funded journals require nonnegative batches and a full-speed replay");
        }
        timing = start == null ? null : new ItchReplayTiming(LocalTime.parse(start).toNanoOfDay(),
                config.until, config.workers);
    }

    public static void main(String[] args) throws IOException, InterruptedException {
        var experiment = new ItchShadowDay(Config.parse(args));
        int exit = experiment.run();
        if (exit != 0) System.exit(exit);
    }

    private int run() throws IOException, InterruptedException {
        Files.createDirectory(config.output);
        assignWorkers();
        for (int id = 0; id < config.workers; id++) {
            Path journal = journalBatch == 0 ? null : config.output.resolve("worker-" + id + ".journal");
            workers.add(new Worker(id, config.terminalBudget, config.adaptiveCache, timing, journal, journalBatch));
        }
        long start = System.nanoTime();
        var process = (com.sun.management.OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
        long cpuStart = process.getProcessCpuTime();
        try {
            scan(start);
            for (var worker : workers) worker.signal(END);
            if (timing != null) timing.awaitWindowEnd();
            for (var worker : workers) worker.thread.join();
            for (var worker : workers) worker.check();
        } catch (IOException ex) {
            failure = ex.getMessage();
        } finally {
            for (var worker : workers) if (worker.thread.isAlive()) worker.thread.interrupt();
        }
        long elapsed = System.nanoTime() - start;
        long javaCpu = process.getProcessCpuTime() - cpuStart;
        updateHeap();
        Map<String, Object> report = report(elapsed, javaCpu);
        if (timing != null && failure == null) {
            report.put("warmup_book_updates", warmUpdates);
            report.put("market_1x", timing.write(config.output.resolve("timed-seconds.csv")));
        }
        Path target = config.output.resolve("report.json");
        Files.writeString(target, ItchShadow.json(report) + "\n");
        if (failure == null) writeSeries();
        String status = (String) report.get("status");
        System.out.println(status + " " + target);
        return status.equals("PASS") ? 0 : status.equals("MISMATCH") ? 1 : 2;
    }

    private record Activity(int locate, long weight) {}
    private record WorkerLoad(int worker, long weight) {}

    private void assignWorkers() throws IOException {
        for (int locate = 0; locate < routes.length; locate++) routes[locate] = locate % config.workers;
        if (config.weights == null) return;
        var activity = new ArrayList<Activity>();
        try (var file = Files.newBufferedReader(config.weights)) {
            if (!"stock_locate,symbol,issue_class,etp,test,trade_prints,published_shares".equals(file.readLine())) {
                throw new IOException("Expected ItchDay day-symbols.csv");
            }
            for (String line; (line = file.readLine()) != null;) {
                String[] row = line.split(",");
                activity.add(new Activity(Integer.parseInt(row[0]), Math.max(100, Long.parseLong(row[5]))));
            }
        }
        activity.sort(Comparator.comparingLong(Activity::weight).reversed().thenComparingInt(Activity::locate));
        var queue = new PriorityQueue<>(Comparator.comparingLong(WorkerLoad::weight).thenComparingInt(WorkerLoad::worker));
        for (int worker = 0; worker < config.workers; worker++) queue.add(new WorkerLoad(worker, 0));
        for (var symbol : activity) {
            var worker = queue.remove();
            routes[symbol.locate] = worker.worker;
            queue.add(new WorkerLoad(worker.worker, worker.weight + symbol.weight));
        }
    }

    private void scan(long start) throws IOException, InterruptedException {
        Process decoder = config.decoder == null ? null
                : new ProcessBuilder(config.decoder, "-d", "-c", "--verify", "-P", Integer.toString(config.decoderThreads),
                        "--", config.archive.toString()).redirectError(ProcessBuilder.Redirect.INHERIT).start();
        boolean stoppedAtBoundary = false;
        boolean consumed = false;
        try (var feed = new ItchHistory.Feed(decoder == null ? nativeGzip(config.archive) : decoder.getInputStream())) {
            var frame = new ItchTradeExport.Frame();
            for (char type; (type = feed.nextOrEof()) != 0;) {
                frame.move(feed.fields, 0);
                if (config.until != null && frame.time() >= config.until) {
                    stoppedAtBoundary = true;
                    break;
                }
                session.accept(frame, type);
                lastTime = frame.time();
                if (type >= sourceMessageCounts.length) throw new IOException("Invalid message type at " + session.frames);
                boolean measured = timing == null || lastTime >= timing.start;
                if (measured && timing != null && timing.epoch == 0) startWindow(start);
                if (measured) sourceMessageCounts[type]++;
                if (ItchTradeExport.hasStateOrTape(type) || type == 'H') {
                    int locate = frame.locate();
                    boolean book = ItchHistory.isBookUpdate(type);
                    if (book && measured) {
                        inputUpdates++;
                        seconds[Math.toIntExact(lastTime / SECOND)]++;
                        if (timing != null) timing.arrivals[(int) ((lastTime - timing.start) / ItchReplayTiming.MILLIS)]++;
                    }
                    if (book && !measured) warmUpdates++;
                    if (measured || book || type == 'R' || type == 'H') {
                        if (measured && timing != null && timing.nextTick(lastTime)) {
                            for (var worker : workers) worker.flush();
                            timing.awaitTick(lastTime);
                        }
                        workers.get(routes[locate]).append(feed, session.frames);
                    }
                }
                if (session.frames % 20_000_000L == 0) {
                    for (var worker : workers) worker.check();
                    updateHeap();
                    System.err.printf("frames=%d source_time_et=%s updates=%d elapsed_s=%.2f sampled_heap_mib=%d%n",
                            session.frames, LocalTime.ofNanoOfDay(lastTime), inputUpdates,
                            (System.nanoTime() - start) / (double) SECOND, sampledUsedHeap >> 20);
                }
            }
            if (timing != null && (!stoppedAtBoundary || timing.epoch == 0)) {
                throw new IOException("Archive did not cover the requested paced window");
            }
            if (!stoppedAtBoundary) session.finish();
            consumed = true;
        } finally {
            if (decoder != null) {
                if (stoppedAtBoundary || !consumed) decoder.destroy();
                int status = decoder.waitFor();
                if (consumed && !stoppedAtBoundary && status != 0) {
                    throw new IOException("Parallel decoder exited " + status);
                }
            }
        }
        complete = !stoppedAtBoundary;
    }

    private void startWindow(long start) throws IOException, InterruptedException {
        for (var worker : workers) worker.signal(SEED);
        for (var worker : workers) {
            while (!worker.seeded.await(100, TimeUnit.MILLISECONDS)) worker.check();
            timing.liveOrders += worker.initialLiveOrders;
            worker.backpressureNs = 0;
            worker.maxQueued = 0;
        }
        timing.preparationNs = System.nanoTime() - start;
        timing.epoch = System.nanoTime();
        System.err.printf("Starting 1x window %s–%s ET with %,d initial visible orders.%n",
                LocalTime.ofNanoOfDay(timing.start), LocalTime.ofNanoOfDay(timing.end), timing.liveOrders);
    }

    private static InputStream nativeGzip(Path archive) throws IOException {
        var compressed = new BufferedInputStream(Files.newInputStream(archive), 1 << 19);
        try {
            return new GZIPInputStream(compressed, 1 << 19);
        } catch (IOException error) {
            compressed.close();
            throw error;
        }
    }

    private void updateHeap() {
        sampledUsedHeap = Math.max(sampledUsedHeap, ManagementFactory.getMemoryMXBean().getHeapMemoryUsage().getUsed());
    }

    private Map<String, Object> report(long elapsed, long javaCpu) throws IOException {
        var totals = new LinkedHashMap<String, Long>();
        var shards = new ArrayList<Map<String, Object>>();
        Map<String, Object> firstDifference = null, firstShardFailure = null;
        long symbols = 0;
        if (failure == null) {
            for (var worker : workers) {
                var counts = worker.shadow.namedCounts();
                counts.forEach((key, value) -> totals.merge(key, value, Long::sum));
                firstDifference = earlier(firstDifference, worker.shadow.firstDifference());
                firstShardFailure = earlier(firstShardFailure, worker.shadow.firstFailure());
                symbols += worker.shadow.symbolCount();
                shards.add(Map.of("worker", worker.thread.getName(), "symbols", worker.shadow.symbolCount(),
                        "book_updates", counts.get("book_updates"), "max_queued_batches", worker.maxQueued,
                        "reader_backpressure_ns", worker.backpressureNs, "journal", worker.shadow.journalMetrics()));
            }
        }
        long compared = totals.getOrDefault("compared", 0L);
        String status;
        if (failure != null || totals.getOrDefault("data_gap_books", 0L) > 0) status = "DATA_GAP";
        else if (firstDifference != null || totals.getOrDefault("engine_failure_books", 0L) > 0) status = "MISMATCH";
        else if (compared == 0) status = "INSUFFICIENT_OBSERVABILITY";
        else status = "PASS";
        int peak = 0;
        for (int second = 1; second < seconds.length; second++) if (seconds[second] > seconds[peak]) peak = second;
        var report = new LinkedHashMap<String, Object>();
        report.put("status", status);
        report.put("full_file_verified", complete && failure == null ? 1 : 0);
        report.put("path", journalBatch == 0 ? "ALL_ITCH_5_0_DATA_TO_MATCHING_ENGINE_WITH_INFERRED_IOC"
                : "ALL_ITCH_5_0_DATA_TO_FUNDED_TRADING_CORE_WITH_SHARDED_DURABLE_JOURNALS");
        if (journalBatch > 0) report.put("journal_force_batch_records", journalBatch);
        report.put("archive", config.archive.getFileName().toString());
        report.put("archive_bytes", Files.size(config.archive));
        report.put("engine_revision", config.revision);
        report.put("source_last_time_et", LocalTime.ofNanoOfDay(lastTime).toString());
        report.put("until_et_exclusive", config.until == null ? null : LocalTime.ofNanoOfDay(config.until).toString());
        report.put("frames_scanned", session.frames);
        report.put("source_book_updates", inputUpdates);
        var messageCounts = new LinkedHashMap<String, Long>();
        for (int type = 0; type < sourceMessageCounts.length; type++) {
            if (sourceMessageCounts[type] != 0) messageCounts.put(String.valueOf((char) type), sourceMessageCounts[type]);
        }
        report.put("source_message_counts", messageCounts);
        report.put("symbols", symbols);
        report.put("matching_workers", config.workers);
        report.put("external_decoder_threads", config.decoder == null ? 0 : config.decoderThreads);
        report.put("terminal_order_evict_threshold", config.terminalBudget);
        report.put("adaptive_terminal_eviction", config.adaptiveCache ? 1 : 0);
        report.put("partition_weight_file", config.weights == null ? null : config.weights.getFileName().toString());
        report.put("max_sampled_used_heap_bytes", sampledUsedHeap);
        report.put("configured_max_heap_bytes", Runtime.getRuntime().maxMemory());
        report.put("wall_ns_scan_and_matching", elapsed);
        report.put("java_cpu_ns", javaCpu);
        report.put("source_peak_updates_per_second", seconds[peak]);
        report.put("source_peak_second_et", LocalTime.ofSecondOfDay(peak).toString());
        report.put("counts", totals);
        report.put("displayed_execution_coverage", Map.of("compared", compared,
                "total", sourceMessageCounts['E'] + sourceMessageCounts['C']));
        report.put("workers", shards);
        report.put("first_difference", firstDifference);
        report.put("first_symbol_failure", firstShardFailure);
        report.put("archive_or_worker_failure", failure);
        return report;
    }

    private void writeSeries() throws IOException {
        try (var file = Files.newBufferedWriter(config.output.resolve("source-seconds.csv"))) {
            file.write("time_et,source_book_updates\n");
            for (int second = 0; second < seconds.length; second++) {
                if (seconds[second] != 0) file.write(LocalTime.ofSecondOfDay(second) + "," + seconds[second] + "\n");
            }
        }
    }

    private static Map<String, Object> earlier(Map<String, Object> left, Map<String, Object> right) {
        if (left == null) return right;
        if (right == null) return left;
        return (long) left.get("file_ordinal") <= (long) right.get("file_ordinal") ? left : right;
    }
}
