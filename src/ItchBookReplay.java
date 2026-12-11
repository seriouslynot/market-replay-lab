import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalTime;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.BitSet;

/** Replays every visible-book update in a window at 1x after rebuilding its starting state. */
public final class ItchBookReplay {
    private static final long SECOND = 1_000_000_000L;
    private static final int LOCATES = 65_536;

    private record Window(long start, long end) {
        long duration() { return end - start; }
        int seconds() { return (int) (duration() / SECOND); }
        int bucket(long stamp) { return (int) ((stamp - start) / SECOND); }
        String clock(int bucket) { return LocalTime.ofNanoOfDay(start + bucket * SECOND).toString(); }
    }

    private record BookSize(long orders, long levels, int nonempty, int initialized) {}

    private record Tape(ItchPeak.Book[] books, ArrayList<ItchPeak.Event> events, BitSet active,
                        BitSet productionActive, long[] raw, long[] tradePrints, long[] dueBySecond,
                        long warmUpdates, long throughOrdinal, long preparationNs, BookSize initial) {}

    private record Timing(long[] completion, long wallNs, long lastCompletionNs) {}

    private record SecondStats(long sourceFrames, long tradePrints, long due, long applied,
                               long backlog, long peakBacklog, long late,
                               long p99, long maximum) {}

    private record Stats(SecondStats[] seconds, long peakBacklog, int peakBacklogSecond, long deadlineBacklog,
                         long late, long p50, long p95, long p99, long p999, long maximum) {}

    public static void main(String[] args) throws IOException {
        if (args.length != 5) throw new IllegalArgumentException(
                "Usage: ItchBookReplay archive.gz start-et end-et day-seconds.csv new-output-dir");
        Window window = new Window(LocalTime.parse(args[1]).toNanoOfDay(), LocalTime.parse(args[2]).toNanoOfDay());
        if (window.duration() <= 0 || window.start % SECOND != 0 || window.end % SECOND != 0) {
            throw new IllegalArgumentException("Expected an increasing whole-second window");
        }
        var archive = Path.of(args[0]);
        var reference = Path.of(args[3]);
        var output = Path.of(args[4]);
        long[][] expected = expectedSeconds(reference, window);
        Path outputParent = output.toAbsolutePath().getParent();
        Files.createDirectories(outputParent);
        Files.createDirectory(output);

        Tape tape = load(archive, window, expected);
        for (int i = 0; i < window.seconds(); i++) {
            if (tape.raw[i] != expected[i][0] || tape.dueBySecond[i] != expected[i][1]
                    || tape.tradePrints[i] != expected[i][2]) {
                throw new IOException("Input differs from full-archive counts at " + window.clock(i));
            }
        }
        System.out.printf("Prepared %,d updates across %,d locates. Initial live orders %,d. Starting %d s at 1x.%n",
                tape.events.size(), tape.active.cardinality(), tape.initial.orders, window.seconds());
        Timing timing = apply(tape, window);
        Stats stats = statistics(tape, window, timing);
        BookSize finalSize = size(tape.books, true);
        writeSeconds(output.resolve("book-seconds.csv"), window, stats);
        int peakSecond = 0;
        for (int i = 1; i < window.seconds(); i++) {
            if (stats.seconds[i].due > stats.seconds[peakSecond].due) peakSecond = i;
        }
        SecondStats peak = stats.seconds[peakSecond];
        Files.writeString(output.resolve("book-summary.json"), """
                {
                  "integrity":"PASS", "window_et":["%s","%s"], "source_window_seconds":%d,
                  "compressed_bytes":%d, "reference_seconds_matched":%d,
                  "raw_frames_in_window":%d, "trade_prints_in_window":%d, "book_updates":%d,
                  "active_book_locates":%d, "production_book_locates":%d,
                  "initial_orders":%d, "initial_price_levels":%d, "initial_nonempty_books":%d,
                  "ending_orders":%d, "ending_price_levels":%d, "ending_nonempty_books":%d, "books_verified":%d,
                  "warmup_book_updates":%d, "frames_read_to_window_end":%d, "preparation_ns":%d,
                  "wall_ns":%d, "last_apply_elapsed_ns":%d, "drain_after_window_ns":%d,
                  "updates_past_source_second_end":%d, "peak_backlog_updates":%d, "peak_backlog_clock_second_et":"%s",
                  "backlog_at_window_end_updates":%d, "applied_before_window_end":%d,
                  "lag_ns":{"p50":%d,"p95":%d,"p99":%d,"p999":%d,"max":%d},
                  "peak_source_second":{"time_et":"%s","source_updates":%d,"applied_in_clock_second":%d,
                    "backlog_at_second_end":%d,"peak_backlog_in_clock_second":%d,"late_source_updates":%d,
                    "source_updates_p99_lag_ns":%d,"source_updates_max_lag_ns":%d}
                }
                """.formatted(args[1], args[2], window.seconds(), Files.size(archive), window.seconds(),
                Arrays.stream(tape.raw).sum(), Arrays.stream(tape.tradePrints).sum(), tape.events.size(),
                tape.active.cardinality(), tape.productionActive.cardinality(), tape.initial.orders,
                tape.initial.levels, tape.initial.nonempty, finalSize.orders, finalSize.levels, finalSize.nonempty,
                finalSize.initialized, tape.warmUpdates, tape.throughOrdinal, tape.preparationNs,
                timing.wallNs, timing.lastCompletionNs, Math.max(0, timing.lastCompletionNs - window.duration()),
                stats.late, stats.peakBacklog, window.clock(stats.peakBacklogSecond), stats.deadlineBacklog,
                tape.events.size() - stats.deadlineBacklog, stats.p50, stats.p95, stats.p99, stats.p999, stats.maximum,
                window.clock(peakSecond), peak.due, peak.applied, peak.backlog, peak.peakBacklog, peak.late,
                peak.p99, peak.maximum));
        System.out.printf("Applied %,d updates. P99 %.3f ms, peak backlog %,d, end backlog %,d.%n",
                tape.events.size(), stats.p99 / 1e6, stats.peakBacklog, stats.deadlineBacklog);
    }

    private static long[][] expectedSeconds(Path csv, Window window) throws IOException {
        long[][] result = new long[window.seconds()][];
        try (var rows = Files.lines(csv)) {
            var input = rows.iterator();
            var header = Arrays.asList(input.next().split(","));
            int clock = header.indexOf("time_et");
            int frames = header.indexOf("frames");
            int book = header.indexOf("book_update_messages");
            int prints = header.indexOf("trade_prints");
            if (Math.min(Math.min(clock, frames), Math.min(book, prints)) < 0) {
                throw new IOException("Unsupported day activity CSV");
            }
            while (input.hasNext()) {
                var row = input.next().split(",");
                long stamp = LocalTime.parse(row[clock]).toNanoOfDay();
                if (stamp < window.start || stamp >= window.end) continue;
                int i = window.bucket(stamp);
                if (result[i] != null) throw new IOException("Duplicate reference second " + row[clock]);
                result[i] = new long[]{Long.parseLong(row[frames]), Long.parseLong(row[book]),
                        Long.parseLong(row[prints])};
            }
        }
        if (Arrays.stream(result).anyMatch(row -> row == null)) {
            throw new IOException("Reference does not cover the whole replay window");
        }
        return result;
    }

    private static Tape load(Path archive, Window window, long[][] expected) throws IOException {
        long began = System.nanoTime();
        var books = new ItchPeak.Book[LOCATES];
        var events = new ArrayList<ItchPeak.Event>(Math.toIntExact(Arrays.stream(expected).mapToLong(row -> row[1]).sum()));
        var active = new BitSet(LOCATES);
        var productionActive = new BitSet(LOCATES);
        var symbols = new String[LOCATES];
        var production = new BitSet(LOCATES);
        var raw = new long[window.seconds()];
        var prints = new long[window.seconds()];
        var due = new long[window.seconds()];
        long ordinal = 0, previous = -1, warmUpdates = 0;
        boolean reachedEnd = false;
        try (var feed = new ItchHistory.Feed(archive)) {
            for (char type; (type = feed.nextOrEof()) != 0; ) {
                long stamp = feed.time();
                ordinal++;
                if (stamp < previous) throw new IOException("Timestamp regressed at frame " + ordinal);
                previous = stamp;
                if (stamp >= window.end) {
                    reachedEnd = true;
                    break;
                }
                int locate = feed.locate();
                if (type == 'R') {
                    symbols[locate] = feed.symbol();
                    production.set(locate, feed.bytes[29] == 'P');
                }
                boolean book = ItchHistory.isBookUpdate(type);
                if (stamp >= window.start) {
                    int bucket = window.bucket(stamp);
                    raw[bucket]++;
                    if (feed.shares(type) > 0) prints[bucket]++;
                    if (book) {
                        due[bucket]++;
                        events.add(ItchPeak.Event.read(feed, type));
                        active.set(locate);
                        if (production.get(locate)) productionActive.set(locate);
                    }
                } else if (book) {
                    try {
                        apply(books, ItchPeak.Event.read(feed, type));
                    } catch (IllegalStateException bad) {
                        throw new IOException("Warm-up frame " + ordinal + " for " + symbols[locate]
                                + " at " + LocalTime.ofNanoOfDay(stamp), bad);
                    }
                    warmUpdates++;
                    if (warmUpdates % 100_000_000 == 0) {
                        System.out.printf("Warm-up applied %,d updates through %s ET.%n", warmUpdates,
                                LocalTime.ofNanoOfDay(stamp).withNano(0));
                    }
                }
            }
        }
        if (!reachedEnd || events.isEmpty()) throw new IOException("Archive did not cover the requested window");
        BookSize initial = size(books, true);
        return new Tape(books, events, active, productionActive, raw, prints, due, warmUpdates, ordinal,
                System.nanoTime() - began, initial);
    }

    private static void apply(ItchPeak.Book[] books, ItchPeak.Event event) {
        int locate = event.locate();
        if (books[locate] == null) books[locate] = new ItchPeak.Book();
        books[locate].apply(event);
    }

    private static Timing apply(Tape tape, Window window) {
        long[] completion = new long[tape.events.size()];
        long epoch = System.nanoTime() + 10_000_000;
        for (int i = 0; i < completion.length; i++) {
            ItchPeak.Event event = tape.events.get(i);
            ItchDay.await(epoch + event.time() - window.start);
            apply(tape.books, event);
            completion[i] = System.nanoTime() - epoch;
        }
        ItchDay.await(epoch + window.duration());
        return new Timing(completion, System.nanoTime() - epoch, completion[completion.length - 1]);
    }

    private static Stats statistics(Tape tape, Window window, Timing timing) {
        long[] completion = timing.completion;
        long[] lag = new long[completion.length];
        var stats = new SecondStats[window.seconds()];
        int arrived = 0, applied = 0, overallPeakSecond = 0;
        long overallPeak = 0, totalLate = 0;
        for (int bucket = 0; bucket < stats.length; bucket++) {
            long cutoff = (bucket + 1L) * SECOND;
            int sourceStart = arrived, appliedStart = applied;
            long peak = arrived - applied, late = 0;
            while (arrived < completion.length) {
                long due = tape.events.get(arrived).time() - window.start;
                if (due >= cutoff) break;
                while (applied < completion.length && completion[applied] <= due) applied++;
                lag[arrived] = completion[arrived] - due;
                if (completion[arrived] >= cutoff) late++;
                arrived++;
                peak = Math.max(peak, arrived - applied);
            }
            while (applied < completion.length && completion[applied] < cutoff) applied++;
            Arrays.sort(lag, sourceStart, arrived);
            stats[bucket] = new SecondStats(tape.raw[bucket], tape.tradePrints[bucket], arrived - sourceStart,
                    applied - appliedStart, arrived - applied, peak, late,
                    percentile(lag, sourceStart, arrived, .99), percentile(lag, sourceStart, arrived, 1));
            if (peak > overallPeak) {
                overallPeak = peak;
                overallPeakSecond = bucket;
            }
            totalLate += late;
        }
        Arrays.sort(lag);
        return new Stats(stats, overallPeak, overallPeakSecond, completion.length - applied, totalLate,
                percentile(lag, 0, lag.length, .50), percentile(lag, 0, lag.length, .95),
                percentile(lag, 0, lag.length, .99), percentile(lag, 0, lag.length, .999), lag[lag.length - 1]);
    }

    private static long percentile(long[] sorted, int start, int end, double fraction) {
        return start == end ? 0 : sorted[start + (int) Math.ceil((end - start) * fraction) - 1];
    }

    private static BookSize size(ItchPeak.Book[] books, boolean validate) {
        long orders = 0, levels = 0;
        int nonempty = 0, initialized = 0;
        for (var book : books) {
            if (book == null) continue;
            if (validate) book.verify();
            initialized++;
            if (!book.orders.isEmpty()) nonempty++;
            orders += book.orders.size();
            levels += book.bids.size() + book.asks.size();
        }
        return new BookSize(orders, levels, nonempty, initialized);
    }

    private static void writeSeconds(Path path, Window window, Stats stats) throws IOException {
        try (var out = Files.newBufferedWriter(path)) {
            out.write("time_et,raw_frames,trade_prints,book_updates_due,book_updates_applied,"
                    + "backlog_at_second_end,peak_backlog,source_updates_late,p99_lag_ns,max_lag_ns\n");
            for (int i = 0; i < stats.seconds.length; i++) {
                var s = stats.seconds[i];
                out.write("%s,%d,%d,%d,%d,%d,%d,%d,%d,%d%n".formatted(window.clock(i), s.sourceFrames,
                        s.tradePrints, s.due, s.applied, s.backlog, s.peakBacklog, s.late, s.p99, s.maximum));
            }
        }
    }
}
