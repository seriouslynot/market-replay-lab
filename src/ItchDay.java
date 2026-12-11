import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalTime;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.locks.LockSupport;

/** Streams every Nasdaq ITCH frame and measures the same aggregation path at 1x. */
public final class ItchDay {
    private static final long SECOND = 1_000_000_000L;
    private static final int DAY = 86_400;
    private static final int WINDOW_SECONDS = 300;
    private static final int LOCATES = 65_536;

    private static final class Bucket {
        long frames, trades, shares, auctionTrades, auctionShares, updates, breaks;
        long testTrades, testShares;
        long lateFrames, lateTrades, overTenMs, maxLag;
        long continuousShares() { return shares - auctionShares; }
        long productionTrades() { return trades - testTrades; }

        boolean sameInput(Bucket other) {
            return frames == other.frames && trades == other.trades && shares == other.shares
                    && auctionTrades == other.auctionTrades && auctionShares == other.auctionShares
                    && updates == other.updates && breaks == other.breaks
                    && testTrades == other.testTrades && testShares == other.testShares;
        }
    }

    private record Issue(String symbol, char classification, boolean etp, boolean test) {
        boolean common() { return !etp && (classification == 'C' || classification == 'O'); }
    }

    private static final class Tape {
        final Issue[] issues = new Issue[LOCATES];
        final Bucket[] seconds;
        final long[] printsByLocate = new long[LOCATES];
        final long[] sharesByLocate = new long[LOCATES];
        final Bucket total = new Bucket();
        final int start;
        long first = -1, last = -1, open = -1, close = -1, elapsed, readAhead, firstWindowOrdinal;
        long regressions;

        Tape(int start, int end) {
            this.start = start;
            seconds = new Bucket[end - start];
            Arrays.setAll(seconds, index -> new Bucket());
        }

        void directory(ItchHistory.Feed feed) {
            issues[feed.locate()] = new Issue(feed.symbol(), (char) feed.bytes[26],
                    feed.bytes[33] == 'Y', feed.bytes[29] == 'T');
        }

        boolean accept(ItchHistory.Feed feed, char type, long time) throws IOException {
            if (first < 0) first = time;
            if (time < last) regressions++;
            last = time;
            if (type == 'S' && feed.bytes[11] == 'Q') open = time;
            if (type == 'S' && feed.bytes[11] == 'M') close = time;
            int locate = feed.locate();
            long quantity = feed.shares(type);
            if (quantity < 0) throw new IOException("Invalid trade quantity for locate " + locate);
            if (type == 'C' && feed.bytes[31] != 'Y' && feed.bytes[31] != 'N')
                throw new IOException("Invalid printable flag for locate " + locate);
            boolean test = false;
            if (quantity > 0) {
                var issue = issues[locate];
                if (issue == null) throw new IOException("Trade before directory for locate " + locate);
                test = issue.test;
                printsByLocate[locate]++;
                sharesByLocate[locate] += quantity;
            }
            var bucket = seconds[(int) (time / SECOND) - start];
            boolean update = ItchHistory.isBookUpdate(type);
            add(bucket, type, quantity, update, test);
            add(total, type, quantity, update, test);
            return quantity > 0;
        }

        static void add(Bucket bucket, char type, long shares, boolean bookUpdate, boolean test) {
            bucket.frames++;
            if (shares > 0) {
                bucket.trades++;
                bucket.shares += shares;
                if (test) {
                    bucket.testTrades++;
                    bucket.testShares += shares;
                }
                if (type == 'Q') {
                    bucket.auctionShares += shares;
                    bucket.auctionTrades++;
                }
            }
            if (bookUpdate) bucket.updates++;
            if (type == 'B') bucket.breaks++;
        }

        void observeLag(long stamp, long lag, boolean trade) {
            var bucket = seconds[(int) (stamp / SECOND) - start];
            bucket.maxLag = Math.max(bucket.maxLag, lag);
            total.maxLag = Math.max(total.maxLag, lag);
            if (lag >= 10_000_000) { bucket.overTenMs++; total.overTenMs++; }
            // Compare completion with the end of this event's source second.
            if (lag >= SECOND - stamp % SECOND) {
                bucket.lateFrames++;
                total.lateFrames++;
                if (trade) { bucket.lateTrades++; total.lateTrades++; }
            }
        }

        long countIssues(boolean onlyTraded, boolean common, boolean excludeTest) {
            long count = 0;
            for (int i = 0; i < issues.length; i++) {
                var issue = issues[i];
                if (issue != null && (!onlyTraded || printsByLocate[i] > 0)
                        && (!common || issue.common()) && (!excludeTest || !issue.test)) count++;
            }
            return count;
        }

        int peak(java.util.function.ToLongFunction<Bucket> value) {
            int winner = 0;
            for (int i = 1; i < seconds.length; i++) {
                if (value.applyAsLong(seconds[i]) > value.applyAsLong(seconds[winner])) winner = i;
            }
            return winner + start;
        }
    }

    public static void main(String[] args) throws IOException {
        boolean scanOnly = args.length == 3 && args[2].equals("--scan-only");
        if (args.length != 2 && !scanOnly)
            throw new IllegalArgumentException("Usage: ItchDay archive.gz new-output-directory [--scan-only]");
        Path archive = Path.of(args[0]);
        Path output = Path.of(args[1]);
        Files.createDirectory(output);

        Tape day = scan(archive);
        int peak = day.peak(Bucket::productionTrades);
        if (day.total.productionTrades() == 0) throw new IOException("No production trade prints");
        writeSeconds(output.resolve("day-seconds.csv"), day);
        writeIssues(output.resolve("day-symbols.csv"), day);

        int firstSecond = (int) (day.first / SECOND);
        int lastSecondExclusive = (int) (day.last / SECOND) + 1;
        int start = Math.max(firstSecond, Math.min(peak - WINDOW_SECONDS / 2, lastSecondExclusive - WINDOW_SECONDS));
        int end = Math.min(start + WINDOW_SECONDS, lastSecondExclusive);
        Files.writeString(output.resolve("day-summary.json"), """
                {
                  "compressed_bytes":%d, "elapsed_ns":%d, "first_ns_et":%d, "last_ns_et":%d,
                  "start_market_hours_ns_et":%d, "end_market_hours_ns_et":%d, "timestamp_regressions":%d,
                  "directory_locates":%d, "traded_locates":%d, "traded_non_test_locates":%d,
                  "traded_common_and_ordinary_non_etp_non_test_locates":%d,
                  "counts":%s,
                  "peak_by_production_print_count_et":"%s", "peak_by_share_volume_et":"%s", "peak_by_book_messages_et":"%s",
                  "timed_window_start_et":"%s", "timed_window_end_exclusive_et":"%s"
                }
                """.formatted(Files.size(archive), day.elapsed, day.first, day.last, day.open, day.close,
                day.regressions, day.countIssues(false, false, false), day.countIssues(true, false, false),
                day.countIssues(true, false, true), day.countIssues(true, true, true), counts(day.total),
                clock(peak), clock(day.peak(bucket -> bucket.shares)), clock(day.peak(bucket -> bucket.updates)),
                clock(start), clock(end)));
        System.out.printf(Locale.ROOT, "Full scan %.3fs, %,d frames, %,d prints, peak %s.%n",
                day.elapsed / (double) SECOND, day.total.frames, day.total.trades, clock(peak));
        if (scanOnly) return;
        System.out.printf("Preparing the 1x window %s–%s ET.%n", clock(start), clock(end));

        Tape timed = timeWindow(archive, start, end);
        for (int second = start; second < end; second++) {
            if (!day.seconds[second].sameInput(timed.seconds[second - start])) {
                throw new IOException("Timed input differs from the full scan at " + clock(second));
            }
        }
        writeSeconds(output.resolve("peak-seconds.csv"), timed);
        writeIssues(output.resolve("peak-symbols.csv"), timed);
        Files.writeString(output.resolve("peak-summary.json"), """
                {
                  "status":"PASS", "start_et":"%s", "end_exclusive_et":"%s", "input_duration_seconds":%d,
                  "elapsed_ns":%d, "read_ahead_ns":%d, "first_window_frame":%d,
                  "traded_locates":%d, "traded_common_and_ordinary_non_etp_non_test_locates":%d,
                  "counts":%s, "matching_full_scan_seconds":%d,
                  "max_dispatch_to_aggregate_lag_ns":%d, "frames_at_least_10ms_late":%d,
                  "frames_completed_after_source_second":%d, "prints_completed_after_source_second":%d
                }
                """.formatted(clock(start), clock(end), end - start, timed.elapsed, timed.readAhead,
                timed.firstWindowOrdinal, timed.countIssues(true, false, false), timed.countIssues(true, true, true),
                counts(timed.total), end - start, timed.total.maxLag, timed.total.overTenMs,
                timed.total.lateFrames, timed.total.lateTrades));
        System.out.printf(Locale.ROOT, "Timed %.3fs, %,d frames, %,d prints, max lag %.3f ms.%n",
                timed.elapsed / (double) SECOND, timed.total.frames, timed.total.trades, timed.total.maxLag / 1e6);
    }

    private static Tape scan(Path archive) throws IOException {
        Tape day = new Tape(0, DAY);
        boolean started = false, ended = false;
        long began = System.nanoTime();
        try (var feed = new ItchHistory.Feed(archive)) {
            for (char type; (type = feed.nextOrEof()) != 0; ) {
                long time = feed.time();
                if (type == 'S' && feed.bytes[11] == 'O') started = true;
                if (!started || ended || time >= DAY * SECOND) {
                    throw new IOException("Unexpected frame at ordinal " + (day.total.frames + 1));
                }
                if (type == 'R') day.directory(feed);
                day.accept(feed, type, time);
                if (type == 'S' && feed.bytes[11] == 'C') ended = true;
            }
        }
        day.elapsed = System.nanoTime() - began;
        if (!ended) throw new IOException("Archive ended before the End of Messages event");
        return day;
    }

    private static Tape timeWindow(Path archive, int start, int end) throws IOException {
        Tape timed = new Tape(start, end);
        long beforeScan = System.nanoTime();
        long began = 0, ordinal = 0;
        try (var feed = new ItchHistory.Feed(archive)) {
            for (char type; (type = feed.nextOrEof()) != 0; ) {
                ordinal++;
                long stamp = feed.time();
                if (stamp >= end * SECOND) break;
                if (type == 'R') timed.directory(feed);
                if (stamp < start * SECOND) continue;
                if (began == 0) {
                    began = System.nanoTime();
                    timed.readAhead = began - beforeScan;
                    timed.firstWindowOrdinal = ordinal;
                    System.out.println("1x clock started at " + clock(start) + " ET");
                }
                long due = began + stamp - start * SECOND;
                await(due);
                boolean trade = timed.accept(feed, type, stamp);
                timed.observeLag(stamp, Math.max(0, System.nanoTime() - due), trade);
            }
        }
        if (began == 0) throw new IOException("No frames in the selected timed window");
        await(began + (end - start) * SECOND);
        timed.elapsed = System.nanoTime() - began;
        return timed;
    }

    private static void await(long due) {
        long remaining;
        while ((remaining = due - System.nanoTime()) > 0) {
            if (remaining > 50_000) LockSupport.parkNanos(remaining - 30_000);
            else Thread.onSpinWait();
        }
    }

    private static String counts(Bucket bucket) {
        return """
                {"frames":%d,"trade_prints":%d,"published_shares":%d,"auction_prints":%d,"auction_shares":%d,
                "continuous_shares":%d,"book_update_messages":%d,"trade_break_messages":%d,
                "production_trade_prints":%d,"production_published_shares":%d}"""
                .formatted(bucket.frames, bucket.trades, bucket.shares, bucket.auctionTrades, bucket.auctionShares,
                        bucket.continuousShares(), bucket.updates, bucket.breaks,
                        bucket.productionTrades(), bucket.shares - bucket.testShares);
    }

    private static String clock(int second) {
        if (second == DAY) return "24:00:00";
        return LocalTime.ofSecondOfDay(second).format(java.time.format.DateTimeFormatter.ISO_LOCAL_TIME);
    }

    private static void writeSeconds(Path file, Tape tape) throws IOException {
        try (var out = Files.newBufferedWriter(file)) {
            out.write("time_et,frames,trade_prints,published_shares,auction_prints,auction_shares,continuous_shares,"
                    + "book_update_messages,trade_break_messages,late_frames,late_prints,frames_at_least_10ms,max_lag_ns,"
                    + "production_trade_prints,production_published_shares\n");
            for (int i = 0; i < tape.seconds.length; i++) {
                var b = tape.seconds[i];
                out.write("%s,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d%n".formatted(clock(i + tape.start), b.frames,
                        b.trades, b.shares, b.auctionTrades, b.auctionShares, b.continuousShares(), b.updates, b.breaks,
                        b.lateFrames, b.lateTrades, b.overTenMs, b.maxLag, b.productionTrades(), b.shares - b.testShares));
            }
        }
    }

    private static void writeIssues(Path file, Tape tape) throws IOException {
        try (var out = Files.newBufferedWriter(file)) {
            out.write("stock_locate,symbol,issue_class,etp,test,trade_prints,published_shares\n");
            for (int i = 0; i < tape.issues.length; i++) {
                var issue = tape.issues[i];
                if (issue == null || tape.printsByLocate[i] == 0) continue;
                out.write("%d,%s,%c,%b,%b,%d,%d%n".formatted(i, issue.symbol, issue.classification, issue.etp,
                        issue.test, tape.printsByLocate[i], tape.sharesByLocate[i]));
            }
        }
    }
}
