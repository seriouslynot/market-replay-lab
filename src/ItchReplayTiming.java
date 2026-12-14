import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalTime;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.locks.LockSupport;

/** Scheduled market arrivals and worker completions for a bounded 1x window. */
final class ItchReplayTiming {
    static final long MILLIS = 1_000_000L;
    static final long SECOND = 1_000 * MILLIS;
    private static final int BINS = 256;

    static final class Completions {
        final int[] byMillisecond;
        final int[][] lagBySourceSecond;
        long last, maxLag, total;

        Completions(int millis) {
            byMillisecond = new int[millis];
            lagBySourceSecond = new int[millis / 1_000][BINS];
        }

        void record(long due, long done) {
            int millisecond = (int) (done / MILLIS);
            if (millisecond < byMillisecond.length) byMillisecond[millisecond]++;
            long lag = done - due;
            lagBySourceSecond[(int) (due / SECOND)][bucket(lag)]++;
            last = done;
            maxLag = Math.max(lag, maxLag);
            total++;
        }
    }

    final long start, end;
    final int[] arrivals;
    final Completions[] workers;
    long epoch, preparationNs, liveOrders;
    private int tick = -1;

    ItchReplayTiming(long start, long end, int workerCount) {
        if (start < 0 || end <= start || start % SECOND != 0 || end % SECOND != 0
                || end - start > 3_600 * SECOND) {
            throw new IllegalArgumentException("Use a whole-second 1x window of at most one hour");
        }
        this.start = start;
        this.end = end;
        arrivals = new int[(int) ((end - start) / MILLIS)];
        workers = new Completions[workerCount];
        for (int i = 0; i < workerCount; i++) workers[i] = new Completions(arrivals.length);
    }

    boolean nextTick(long stamp) {
        return (stamp - start) / MILLIS != tick;
    }

    void awaitTick(long stamp) throws InterruptedException {
        tick = (int) ((stamp - start) / MILLIS);
        await(epoch + (tick + 1L) * MILLIS);
    }

    void awaitWindowEnd() throws InterruptedException {
        await(epoch + end - start);
    }

    private static void await(long target) throws InterruptedException {
        for (long remaining; (remaining = target - System.nanoTime()) > 0;) {
            if (Thread.interrupted()) throw new InterruptedException();
            if (remaining > 100_000) LockSupport.parkNanos(remaining - 70_000);
            else Thread.onSpinWait();
        }
    }

    private static int bucket(long nanos) {
        if (nanos < 4) return (int) Math.max(0, nanos);
        int shift = 61 - Long.numberOfLeadingZeros(nanos);
        return shift * 4 + (int) (nanos >>> shift);
    }

    private static long percentile(long[] histogram, double factor) {
        long count = 0;
        for (long samples : histogram) count += samples;
        if (count == 0) return 0;
        long target = (long) Math.ceil(count * factor);
        for (int i = 0; i < histogram.length; i++) {
            target -= histogram[i];
            if (target <= 0) return i < 4 ? i : (((long) (4 + i % 4 + 1)) << (i / 4 - 1)) - 1;
        }
        throw new IllegalStateException("Latency histogram count disagrees");
    }

    Map<String, Object> write(Path csv) throws IOException {
        long scheduled = 0, completed = 0, peak = 0, last = 0, maxLag = 0, total = 0;
        int peakSourceSecond = 0, sourcePeak = 0;
        long peakSourceP99 = 0, peakSourceBacklog = 0;
        long[] histogram = new long[BINS];
        try (var out = Files.newBufferedWriter(csv)) {
            out.write("time_et,scheduled,completed,end_backlog,peak_at_ms_boundaries,p99_upper_ns\n");
            for (int second = 0; second < arrivals.length / 1_000; second++) {
                int arrivalsThisSecond = 0, completionsThisSecond = 0;
                long secondPeak = scheduled - completed;
                for (int ms = second * 1_000; ms < (second + 1) * 1_000; ms++) {
                    arrivalsThisSecond += arrivals[ms];
                    scheduled += arrivals[ms];
                    int done = 0;
                    for (var worker : workers) done += worker.byMillisecond[ms];
                    completionsThisSecond += done;
                    completed += done;
                    secondPeak = Math.max(secondPeak, scheduled - completed);
                }
                peak = Math.max(peak, secondPeak);
                long[] secondHistogram = new long[BINS];
                for (var worker : workers) {
                    for (int i = 0; i < BINS; i++) secondHistogram[i] += worker.lagBySourceSecond[second][i];
                }
                for (int i = 0; i < BINS; i++) histogram[i] += secondHistogram[i];
                long p99 = percentile(secondHistogram, .99);
                if (arrivalsThisSecond > sourcePeak) {
                    sourcePeak = arrivalsThisSecond;
                    peakSourceSecond = second;
                    peakSourceP99 = p99;
                    peakSourceBacklog = scheduled - completed;
                }
                out.write(String.format("%s,%d,%d,%d,%d,%d%n", LocalTime.ofNanoOfDay(start + second * SECOND),
                        arrivalsThisSecond, completionsThisSecond, scheduled - completed, secondPeak, p99));
            }
        }
        for (var worker : workers) {
            last = Math.max(last, worker.last);
            maxLag = Math.max(maxLag, worker.maxLag);
            total += worker.total;
        }
        var report = new LinkedHashMap<String, Object>();
        report.put("start_et", LocalTime.ofNanoOfDay(start).toString());
        report.put("end_et_exclusive", LocalTime.ofNanoOfDay(end).toString());
        report.put("pace_quantum_ns", MILLIS);
        report.put("preparation_ns", preparationNs);
        report.put("initial_visible_orders", liveOrders);
        report.put("scheduled_book_updates", scheduled);
        report.put("completed_book_updates", total);
        report.put("peak_backlog_at_ms_boundaries", peak);
        report.put("backlog_at_window_end", scheduled - completed);
        report.put("drain_after_window_ns", Math.max(0, last - (end - start)));
        report.put("p99_lag_upper_ns", percentile(histogram, .99));
        report.put("max_lag_ns", maxLag);
        report.put("peak_source_second_et", LocalTime.ofNanoOfDay(start + peakSourceSecond * SECOND).toString());
        report.put("peak_source_second_p99_upper_ns", peakSourceP99);
        report.put("peak_source_second_end_backlog", peakSourceBacklog);
        return report;
    }
}
