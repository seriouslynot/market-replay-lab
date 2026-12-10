import com.fredlin.trading.core.TradingCore;
import com.fredlin.trading.engine.NewOrder;
import com.fredlin.trading.engine.Side;
import com.fredlin.trading.journal.FileJournal;
import com.fredlin.trading.ledger.Books;
import com.fredlin.trading.recon.Reconciler;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.LockSupport;

/** Replays source timestamps at 1x, with two synthetic commands per print and one durable book per symbol. */
public final class NasdaqTimedReplay {
    private static final long SECOND = 1_000_000_000L;
    private static final long FLUSH_DELAY = 50_000_000L;
    private static final int BATCH = 256;
    private static final int WRITERS = 8;
    private static final int QUEUE = 32768;
    private static final long PRICE = 10000;
    private static final long CASH = 1_000_000_000_000L;
    private static final long POSITION = 10_000_000L;
    private record Event(long offset, int symbol) {}
    private record Tape(long duration, String[] symbols, List<Event> events) {}

    private static final class Book implements AutoCloseable {
        final Path path;
        final FileJournal journal;
        final Books books = new Books();
        final TradingCore core;
        final NewOrder sell, buy;
        final int[] pending = new int[BATCH];
        int size, scenarios, forces;
        long due;

        Book(String symbol, Path folder) {
            path = folder.resolve(symbol + ".journal");
            journal = new FileJournal(path, FileJournal.FsyncPolicy.GROUP);
            core = new TradingCore(symbol, journal, books);
            sell = NewOrder.limit("A", symbol, Side.SELL, PRICE, 1);
            buy = NewOrder.ioc("B", symbol, Side.BUY, PRICE, 1);
            core.deposit("A", CASH, POSITION);
            core.deposit("B", CASH, POSITION);
            core.flush();
        }

        void apply(int index) {
            var maker = core.place(sell);
            var taker = core.place(buy);
            if (!maker.accepted() || !taker.accepted() || taker.trades().size() != 1)
                throw new IllegalStateException("Unexpected order outcome for " + core.symbol() + " at " + index);
            var trade = taker.trades().getFirst();
            if (trade.sellOrderId() != maker.order().orderId() || trade.price() != PRICE || trade.quantity() != 1)
                throw new IllegalStateException("Unexpected fill for " + core.symbol() + " at " + index);
            pending[size++] = index;
            scenarios++;
        }

        void force(long[] durable) {
            core.flush();
            long finished = System.nanoTime();
            for (int i = 0; i < size; i++) durable[pending[i]] = finished;
            size = 0;
            forces++;
        }

        long verify() throws Exception {
            var a = core.account("A").orElseThrow();
            var b = core.account("B").orElseThrow();
            var records = journal.readAll();
            if (a.cashAvailable() != CASH + PRICE * scenarios || b.cashAvailable() != CASH - PRICE * scenarios
                    || a.positionAvailable() != POSITION - scenarios || b.positionAvailable() != POSITION + scenarios
                    || a.cashFrozen() != 0 || b.cashFrozen() != 0 || a.positionFrozen() != 0 || b.positionFrozen() != 0
                    || records.size() != 2L + 2L * scenarios || books.size() != 8L + 4L * scenarios
                    || !Reconciler.reconcile(records, books.postings(), core.accounts(), core.journalSequence()).clean()) {
                throw new IllegalStateException("Journal or ledger differs for " + core.symbol());
            }
            return Files.size(path);
        }

        @Override public void close() { journal.close(); }
    }

    private static final class Writer {
        final ArrayBlockingQueue<Integer> queue = new ArrayBlockingQueue<>(QUEUE);
        final ArrayDeque<Book> dirty = new ArrayDeque<>();
        final Book[] books;
        final List<Event> tape;
        final long[] durable;

        Writer(Book[] books, List<Event> tape, long[] durable) {
            this.books = books;
            this.tape = tape;
            this.durable = durable;
        }

        Void run() throws InterruptedException {
            while (true) {
                var first = dirty.peekFirst();
                if (first != null && first.due <= System.nanoTime()) {
                    dirty.removeFirst().force(durable);
                    continue;
                }
                Integer index = first == null ? queue.take()
                        : queue.poll(Math.max(0, first.due - System.nanoTime()), TimeUnit.NANOSECONDS);
                if (index == null) continue;
                if (index < 0) {
                    while (!dirty.isEmpty()) dirty.removeFirst().force(durable);
                    return null;
                }
                var book = books[tape.get(index).symbol()];
                if (book.size == 0) {
                    book.due = System.nanoTime() + FLUSH_DELAY;
                    dirty.addLast(book);
                }
                book.apply(index);
                if (book.size == BATCH) {
                    dirty.remove(book);
                    book.force(durable);
                }
            }
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 3 || args.length > 4)
            throw new IllegalArgumentException("Usage: NasdaqTimedReplay schedule.tsv journal-dir report-dir [seconds]");
        var tape = load(Path.of(args[0]), args.length == 4 ? Integer.parseInt(args[3]) : 0);
        Path journal = Files.createDirectory(Path.of(args[1]));
        Path report = Files.createDirectories(Path.of(args[2]));
        int size = tape.events().size();
        long[] offered = new long[size], durable = new long[size];
        boolean[] accepted = new boolean[size];
        var books = new Book[tape.symbols().length];
        var writers = new Writer[Math.min(WRITERS, books.length)];
        List<Future<Void>> tasks = new ArrayList<>();
        try {
            for (int i = 0; i < books.length; i++) books[i] = new Book(tape.symbols()[i], journal);
            for (int i = 0; i < writers.length; i++) writers[i] = new Writer(books, tape.events(), durable);
            long epoch;
            try (var pool = Executors.newFixedThreadPool(writers.length)) {
                for (var writer : writers) tasks.add(pool.submit(writer::run));
                try {
                    epoch = System.nanoTime() + 100_000_000L;
                    System.err.printf("Replay started: %,d source events, %d books, %d writers, %.0f seconds at 1x%n",
                            size, books.length, writers.length, tape.duration() / 1e9);
                    long nextProgress = epoch + 30 * SECOND;
                    for (int i = 0; i < size; i++) {
                        var event = tape.events().get(i);
                        waitUntil(epoch + event.offset());
                        offered[i] = System.nanoTime();
                        accepted[i] = writers[event.symbol() % writers.length].queue.offer(i);
                        if (offered[i] >= nextProgress) {
                            for (var task : tasks) if (task.isDone()) task.get();
                            System.err.printf("Source clock %.0f s · %,d attempted%n", event.offset() / 1e9, i + 1);
                            nextProgress += 30 * SECOND;
                        }
                    }
                    for (int i = 0; i < writers.length; i++) {
                        while (!writers[i].queue.offer(-1, 100, TimeUnit.MILLISECONDS)) {
                            if (tasks.get(i).isDone()) tasks.get(i).get();
                        }
                    }
                    for (var task : tasks) task.get(90, TimeUnit.SECONDS);
                    waitUntil(epoch + tape.duration());
                } finally {
                    for (var task : tasks) if (!task.isDone()) task.cancel(true);
                }
            }
            System.err.println("Timed replay finished; checking journals and balances.");
            long disk = 0, force = 0;
            for (var book : books) { disk += book.verify(); force += book.forces; }
            report(tape, epoch, offered, durable, accepted, writers.length, force, disk, report);
        } finally {
            for (var book : books) if (book != null) book.close();
        }
    }

    private static Tape load(Path schedule, int seconds) throws Exception {
        try (var reader = Files.newBufferedReader(schedule)) {
            long duration = Long.parseLong(reader.readLine());
            if (seconds > 0) duration = Math.min(duration, seconds * SECOND);
            var symbols = reader.readLine().split("\t");
            var events = new ArrayList<Event>();
            long last = -1;
            for (String line; (line = reader.readLine()) != null;) {
                int tab = line.indexOf('\t');
                long offset = Long.parseLong(line, 0, tab, 10);
                if (offset >= duration) break;
                int symbol = Integer.parseInt(line, tab + 1, line.length(), 10);
                if (offset < 0 || offset < last || symbol < 0 || symbol >= symbols.length)
                    throw new IllegalArgumentException("Invalid schedule row: " + line);
                events.add(new Event(offset, symbol));
                last = offset;
            }
            if (events.isEmpty()) throw new IllegalArgumentException("No trade events in the selected window");
            return new Tape(duration, symbols, events);
        }
    }

    private static void report(Tape tape, long epoch, long[] offered, long[] durable, boolean[] accepted,
                               int writers, long force, long disk, Path dir) throws Exception {
        int seconds = (int) Math.ceil(tape.duration() / 1e9);
        int[] dueCount = new int[seconds], offerCount = new int[seconds], durableCount = new int[seconds];
        int[] rejectedCount = new int[seconds];
        long[] offerLag = new long[offered.length], durableLag = new long[offered.length];
        long[] absoluteDone = new long[offered.length];
        int acceptedTotal = 0;
        long last = epoch;
        for (int i = 0; i < offered.length; i++) {
            long offset = tape.events().get(i).offset();
            int second = (int) (offset / SECOND);
            dueCount[second]++;
            offerLag[i] = offered[i] - (epoch + offset);
            if (!accepted[i]) { rejectedCount[second]++; continue; }
            if (durable[i] == 0) throw new IllegalStateException("Accepted event was not durably acknowledged: " + i);
            int offerSecond = (int) ((offered[i] - epoch) / SECOND), doneSecond = (int) ((durable[i] - epoch) / SECOND);
            if (offerSecond < seconds) offerCount[offerSecond]++;
            if (doneSecond < seconds) durableCount[doneSecond]++;
            durableLag[acceptedTotal] = durable[i] - (epoch + offset);
            absoluteDone[acceptedTotal++] = durable[i];
            last = Math.max(last, durable[i]);
        }
        int peak = 0;
        for (int i = 1; i < seconds; i++) if (dueCount[i] > dueCount[peak]) peak = i;
        long peakStart = peak * SECOND;
        long peakEnd = Math.min(tape.duration(), peakStart + SECOND);
        int peakDone = 0, peakOffered = 0;
        long peakLast = epoch + peakStart;
        int peakAccepted = 0;
        long[] peakLag = new long[dueCount[peak]];
        for (int i = 0; i < offered.length; i++) {
            long offset = tape.events().get(i).offset();
            if (offset < peakStart || offset >= peakEnd) continue;
            if (offered[i] < epoch + peakEnd) peakOffered++;
            if (accepted[i]) {
                peakLag[peakAccepted++] = durable[i] - (epoch + offset);
                if (durable[i] < epoch + peakEnd) peakDone++;
                peakLast = Math.max(peakLast, durable[i]);
            }
        }
        Arrays.sort(absoluteDone, 0, acceptedTotal);
        int done = 0, plannedAccepted = 0, maxLagBacklog = 0;
        for (int i = 0; i < offered.length; i++) {
            if (!accepted[i]) continue;
            long due = epoch + tape.events().get(i).offset();
            while (done < acceptedTotal && absoluteDone[done] <= due) done++;
            maxLagBacklog = Math.max(maxLagBacklog, ++plannedAccepted - done);
        }
        int durableSoFar = 0, offeredSoFar = 0;
        StringBuilder curve = new StringBuilder("second,source_events,accepted_events_at_wall_time,durable_events_at_wall_time,rejected_source_events,accepted_backlog_at_end\n");
        for (int i = 0; i < seconds; i++) {
            durableSoFar += durableCount[i];
            offeredSoFar += offerCount[i];
            curve.append(String.format(Locale.ROOT,"%d,%d,%d,%d,%d,%d%n", i, dueCount[i], offerCount[i], durableCount[i],
                    rejectedCount[i], offeredSoFar - durableSoFar));
        }
        String result = String.format(Locale.ROOT, """
                {"duration_seconds":%.3f,"books":%d,"writer_threads":%d,"queue_capacity_per_writer":%d,"group_target_ms":%.1f,
                 "max_events_per_group":%d,"source_events":%d,"accepted_events":%d,"rejected_events":%d,"synthetic_orders":%d,
                 "durable_by_window_end":%d,"durable_p99_ms":%.3f,"offer_p99_ms":%.3f,"max_source_time_backlog":%d,
                 "window_drain_ms":%.3f,"group_forces":%d,"journal_bytes":%d,"reconciliation_anomalies":0,
                 "peak":{"source_second":%d,"source_events":%d,"offered_before_second_end":%d,"accepted_events":%d,
                 "durable_before_second_end":%d,"durable_p99_ms":%.3f,"tail_after_second_ms":%.3f},
                 "path":"one Java TradingCore and GROUP FileJournal per symbol, fixed-price one-unit synthetic maker plus IOC, in-process without HTTP"}
                """, tape.duration()/1e9, tape.symbols().length, writers, QUEUE, FLUSH_DELAY/1e6, BATCH, offered.length,
                acceptedTotal, offered.length - acceptedTotal, 2 * acceptedTotal, durableSoFar,
                percentile(durableLag, acceptedTotal), percentile(offerLag, offered.length), maxLagBacklog,
                Math.max(0, last - epoch - tape.duration()) / 1e6, force, disk,
                peak, dueCount[peak], peakOffered, peakAccepted, peakDone, percentile(peakLag, peakAccepted),
                Math.max(0, peakLast - epoch - peakEnd) / 1e6);
        Files.writeString(dir.resolve("report.json"), result);
        Files.writeString(dir.resolve("per-second.csv"), curve);
        System.out.print(result);
    }

    private static double percentile(long[] numbers, int count) {
        if (count == 0) return 0;
        Arrays.sort(numbers, 0, count);
        return numbers[(int) Math.ceil(.99 * count) - 1] / 1e6;
    }

    private static void waitUntil(long deadline) {
        for (long left; (left = deadline - System.nanoTime()) > 0;) {
            if (left > 60_000) LockSupport.parkNanos(left - 40_000);
            else Thread.onSpinWait();
        }
    }
}
