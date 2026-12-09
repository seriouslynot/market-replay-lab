import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalTime;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.BitSet;
import java.util.HashMap;
import java.util.Locale;
import java.util.TreeMap;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.LockSupport;

/** Loops a selected historical peak through a visible order book, with independent arrival timing. */
public final class ItchPeak {
    private record Event(long time, int locate, char type, long id, long replacement,
                         long quantity, long price, boolean buy) {
        static Event read(ItchHistory.Feed feed, char type) {
            var fields = feed.fields;
            long id = fields.getLong(11);
            if (type == 'A' || type == 'F') {
                return new Event(feed.time(), feed.locate(), type, id, 0,
                        Integer.toUnsignedLong(fields.getInt(20)), Integer.toUnsignedLong(fields.getInt(32)),
                        feed.bytes[19] == 'B');
            }
            if (type == 'U') {
                return new Event(feed.time(), feed.locate(), type, id, fields.getLong(19),
                        Integer.toUnsignedLong(fields.getInt(27)), Integer.toUnsignedLong(fields.getInt(31)), false);
            }
            return new Event(feed.time(), feed.locate(), type, id, 0,
                    type == 'D' ? 0 : Integer.toUnsignedLong(fields.getInt(19)), 0, false);
        }
    }

    private record Resting(long price, boolean buy, long quantity) {}
    private static final class Book {
        final HashMap<Long, Resting> orders = new HashMap<>();
        final TreeMap<Long, Long> bids = new TreeMap<>();
        final TreeMap<Long, Long> asks = new TreeMap<>();

        void apply(Event event) {
            if (event.type == 'A' || event.type == 'F') {
                add(event.id, new Resting(event.price, event.buy, event.quantity));
                return;
            }
            Resting order = orders.get(event.id);
            if (order == null) throw new IllegalStateException("Unknown order " + event);
            long removed = event.type == 'D' || event.type == 'U' ? order.quantity : event.quantity;
            if (removed <= 0 || removed > order.quantity) {
                throw new IllegalStateException("Invalid reduction " + event);
            }
            adjust(order, -removed);
            if (removed == order.quantity) orders.remove(event.id);
            else orders.put(event.id, new Resting(order.price, order.buy, order.quantity - removed));
            if (event.type == 'U') add(event.replacement, new Resting(event.price, order.buy, event.quantity));
        }

        private void add(long id, Resting order) {
            if (order.quantity <= 0 || orders.putIfAbsent(id, order) != null) {
                throw new IllegalStateException("Invalid new order " + id);
            }
            adjust(order, order.quantity);
        }

        private void adjust(Resting order, long delta) {
            var side = order.buy ? bids : asks;
            long next = side.getOrDefault(order.price, 0L) + delta;
            if (next < 0) throw new IllegalStateException("Negative shares at " + order.price);
            if (next == 0) side.remove(order.price);
            else side.put(order.price, next);
        }

        void verify() {
            var expectedBids = new HashMap<Long, Long>();
            var expectedAsks = new HashMap<Long, Long>();
            for (var order : orders.values()) {
                (order.buy ? expectedBids : expectedAsks).merge(order.price, order.quantity, Long::sum);
            }
            if (!expectedBids.equals(bids) || !expectedAsks.equals(asks)) {
                throw new IllegalStateException("Price-level totals disagree with the order index");
            }
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 5) throw new IllegalArgumentException(
                "Usage: ItchPeak archive.gz symbols.csv start window-ms report.csv");
        var archive = Path.of(args[0]);
        var selected = new BitSet();
        try (var table = Files.lines(Path.of(args[1]))) {
            table.skip(1).forEach(row -> selected.set(Integer.parseInt(row.split(",", 3)[1])));
        }
        long start = LocalTime.parse(args[2]).toNanoOfDay();
        long duration = Math.multiplyExact(Long.parseLong(args[3]), 1_000_000L);
        if (selected.isEmpty() || duration <= 0) throw new IllegalArgumentException("Empty symbols or window");
        var books = new Book[65_536];
        var events = new ArrayList<Event>();
        var active = new BitSet();
        try (var feed = new ItchHistory.Feed(archive)) {
            long previous = Long.MIN_VALUE;
            while (true) {
                char type = feed.next();
                if (feed.time() >= start + duration) break;
                if (!selected.get(feed.locate()) || !ItchHistory.isBookUpdate(type)) continue;
                var event = Event.read(feed, type);
                if (event.time < previous) throw new IllegalStateException("Out-of-order ITCH timestamps");
                previous = event.time;
                if (books[event.locate] == null) books[event.locate] = new Book();
                if (event.time < start) books[event.locate].apply(event);
                else {
                    events.add(event);
                    active.set(event.locate);
                }
            }
        }
        if (events.isEmpty()) throw new IllegalStateException("No peak events");
        var queue = new ArrayBlockingQueue<Integer>(events.size());
        long[] offered = new long[events.size()];
        long[] completion = new long[events.size()];
        long epoch;
        try (var worker = Executors.newSingleThreadExecutor()) {
            var consumer = worker.submit(() -> {
                for (int i = 0; i < events.size(); i++) {
                    var index = queue.poll(20, TimeUnit.SECONDS);
                    if (index == null) throw new IllegalStateException("Replay stalled");
                    var event = events.get(index);
                    books[event.locate].apply(event);
                    completion[index] = System.nanoTime();
                }
                return null;
            });
            epoch = System.nanoTime() + 20_000_000;
            for (int i = 0; i < events.size(); i++) {
                waitUntil(epoch + events.get(i).time - start);
                offered[i] = System.nanoTime();
                queue.add(i);
            }
            try {
                consumer.get(30, TimeUnit.SECONDS);
            } catch (ExecutionException exception) {
                throw new IllegalStateException("Visible book replay failed", exception.getCause());
            }
        }
        for (var book : books) if (book != null) book.verify();
        long deadline = epoch + duration;
        long[] sourceLag = new long[events.size()];
        long[] completionLag = new long[events.size()];
        int offeredInWindow = 0;
        int completedInWindow = 0;
        for (int i = 0; i < events.size(); i++) {
            long planned = epoch + events.get(i).time - start;
            if (offered[i] <= deadline) offeredInWindow++;
            if (completion[i] <= deadline) completedInWindow++;
            sourceLag[i] = offered[i] - planned;
            completionLag[i] = completion[i] - planned;
        }
        String header = "start_et,window_ms,selected_symbols,active_symbols,planned,offered_by_deadline,"
                + "applied_by_deadline,backlog_at_deadline,drain_ms,offer_p99_ms,apply_p99_ms,book_invariants";
        String result = String.format(Locale.ROOT, "%s,%d,%d,%d,%d,%d,%d,%d,%.3f,%.3f,%.3f,pass%n",
                args[2], duration / 1_000_000, selected.cardinality(), active.cardinality(), events.size(),
                offeredInWindow, completedInWindow, events.size() - completedInWindow,
                Math.max(0, completion[events.size() - 1] - deadline) / 1e6,
                p99(sourceLag) / 1e6, p99(completionLag) / 1e6);
        Files.writeString(Path.of(args[4]), header + "\n" + result);
        System.out.print(header + "\n" + result);
    }

    private static void waitUntil(long deadline) {
        for (long remaining; (remaining = deadline - System.nanoTime()) > 0;) {
            if (remaining > 70_000) LockSupport.parkNanos(remaining - 50_000);
            else Thread.onSpinWait();
        }
    }

    private static long p99(long[] sample) {
        Arrays.sort(sample);
        return sample[(int) Math.ceil(sample.length * .99) - 1];
    }
}
