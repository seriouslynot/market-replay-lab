import java.io.BufferedOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.PrintWriter;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Set;
import java.util.TreeMap;

/** December 10 study. Reads the uncompressed archive once, in wire order. */
public class OrderLife {
    static final long SECOND = 1_000_000_000L;
    static final long OPEN = 34200 * SECOND, CLOSE = 57600 * SECOND;
    static final long[] LIMITS_MS = {1, 10, 100, 1000, 10000, 60000, 600000};
    static final Set<String> SAMPLE = Set.of("AAPL", "NVDA", "SPY", "QQQ", "CFA");

    static class Order {
        long ref, first, birth, posted, shares, price;
        int locate, changes;
        boolean filled, buy;
        Order next;
    }

    // Reuse completed nodes to keep memory proportional to live orders.
    private final Order[] index = new Order[1 << 24];
    private Order free;

    static int bucket(long ref) { return (int) ((ref * 0x9E3779B97F4A7C15L) >>> 40); }

    void insert(Order order) {
        int slot = bucket(order.ref);
        for (Order item = index[slot]; item != null; item = item.next) {
            if (item.ref == order.ref) throw new IllegalStateException("Duplicate " + order.ref);
        }
        order.next = index[slot];
        index[slot] = order;
    }

    Order remove(long ref, int locate) {
        int slot = bucket(ref);
        Order previous = null;
        for (Order item = index[slot]; item != null; item = item.next) {
            if (item.ref == ref && item.locate == locate) {
                if (previous == null) index[slot] = item.next;
                else previous.next = item.next;
                return item;
            }
            previous = item;
        }
        throw new IllegalStateException("Missing " + ref);
    }

    static class Stats {
        long starts, replacements, repriced, resized, both, deletes, noFill, replaced, partial, execution;
        long endExec, endCancel, deletedQty, maxReplacements, fastLarge, fastLargeShares;
        long[] ages = new long[LIMITS_MS.length];

        void apply(char type, Order order, long age, long quantity, long price) {
            switch (type) {
                case 'A', 'F' -> starts++;
                case 'U' -> {
                    replacements++;
                    if (order.price != price) repriced++;
                    if (order.shares != quantity) resized++;
                    if (order.price != price && order.shares != quantity) both++;
                }
                case 'D' -> {
                    deletes++;
                    deletedQty += order.shares;
                    if (!order.filled) noFill++;
                    if (!order.filled && order.shares >= 10000 && age < SECOND / 10) {
                        fastLarge++;
                        fastLargeShares += order.shares;
                    }
                    if (order.changes > 0) replaced++;
                    maxReplacements = Math.max(maxReplacements, order.changes);
                    for (int i = 0; i < LIMITS_MS.length; i++) {
                        if (age < LIMITS_MS[i] * 1_000_000) ages[i]++;
                    }
                }
                case 'X' -> {
                    partial++;
                    if (quantity == order.shares) endCancel++;
                }
                case 'E', 'C' -> {
                    execution++;
                    if (quantity == order.shares) endExec++;
                }
            }
        }

        static void header(PrintWriter out) {
            out.print("group,starts,U,repriced,resized,both,D,noFill,replaced,X,EC,endExec,endX,deletedQty,maxU,fastLarge,fastLargeShares");
            for (long ms : LIMITS_MS) out.print(",ageLt" + ms + "ms");
            out.println();
        }

        void write(PrintWriter out, String label) {
            out.print(label);
            for (long value : new long[]{starts, replacements, repriced, resized, both, deletes, noFill, replaced,
                    partial, execution, endExec, endCancel, deletedQty, maxReplacements, fastLarge, fastLargeShares}) {
                out.print("," + value);
            }
            for (long value : ages) out.print("," + value);
            out.println();
        }
    }

    static class TopBook {
        final TreeMap<Long, Set<Order>> bids = new TreeMap<>(), asks = new TreeMap<>();
        long valid, skipped, total, age100ms, age1s, age10s;

        void add(Order order) {
            var levels = order.buy ? bids : asks;
            levels.computeIfAbsent(order.price, ignored -> new HashSet<>()).add(order);
        }

        void remove(Order order) {
            var levels = order.buy ? bids : asks;
            var level = levels.get(order.price);
            if (!level.remove(order)) throw new IllegalStateException("Missing level member");
            if (level.isEmpty()) levels.remove(order.price);
        }

        void sample(long time) {
            if (bids.isEmpty() || asks.isEmpty() || bids.lastKey() >= asks.firstKey()) {
                skipped++;
                return;
            }
            valid++;
            count(bids.lastEntry().getValue(), time);
            count(asks.firstEntry().getValue(), time);
        }

        void count(Set<Order> level, long time) {
            for (var order : level) {
                long age = time - order.posted;
                total += order.shares;
                if (age >= SECOND / 10) age100ms += order.shares;
                if (age >= SECOND) age1s += order.shares;
                if (age >= 10 * SECOND) age10s += order.shares;
            }
        }
    }

    static long uint(ItchHistory.Feed feed, int offset) {
        return Integer.toUnsignedLong(feed.fields.getInt(offset));
    }

    void scan() throws IOException {
        var periods = new LinkedHashMap<String, Stats>();
        for (String name : new String[]{"day", "pre", "regular", "close5s", "later", "16:00:02", "15:50:00", "close5sFromEarlier"}) {
            periods.put(name, new Stats());
        }
        var names = new String[65536];
        var stocks = new Stats[names.length];
        var sample = new TreeMap<Integer, TopBook>();
        TopBook[] books = new TopBook[names.length];
        long frames = 0, updates = 0, live = 0, last = -1, tick = OPEN;
        int second = 0;
        try (var feed = new ItchHistory.Feed(System.in);
             var types = new BufferedOutputStream(Files.newOutputStream(Path.of("types.bin")), 1 << 20);
             var offsets = new DataOutputStream(Files.newOutputStream(Path.of("offsets.bin")));
             var example = new PrintWriter("example.csv")) {
            example.println("frame,type,time_ns,ref,price,shares");
            types.write(0);
            for (char type; (type = feed.nextOrEof()) != 0;) {
                frames++;
                types.write(type);
                long time = feed.time();
                if (time < last) throw new IOException("Time reversal at " + frames);
                last = time;
                while (second <= time / SECOND) {
                    offsets.writeInt(Math.toIntExact(frames));
                    second++;
                }
                // A tick sees only frames strictly earlier than the boundary.
                while (tick <= time && tick < CLOSE) {
                    for (var book : sample.values()) book.sample(tick);
                    tick += SECOND;
                }
                int locate = feed.locate();
                if (type == 'R') {
                    names[locate] = feed.symbol();
                    stocks[locate] = new Stats();
                    if (SAMPLE.contains(names[locate])) {
                        books[locate] = new TopBook();
                        sample.put(locate, books[locate]);
                    }
                }
                if (!ItchHistory.isBookUpdate(type)) continue;
                updates++;
                long ref = feed.fields.getLong(11), qty = 0, price = 0;
                var book = books[locate];
                Order order;
                if (type == 'A' || type == 'F') {
                    if (free == null) order = new Order();
                    else {
                        order = free;
                        free = free.next;
                    }
                    order.locate = locate;
                    order.ref = order.first = ref;
                    order.birth = order.posted = time;
                    order.changes = 0;
                    order.filled = false;
                    order.buy = feed.bytes[19] == 'B';
                    order.shares = uint(feed, 20);
                    order.price = uint(feed, 32);
                    live++;
                } else {
                    order = remove(ref, locate);
                    if (book != null) book.remove(order);
                    if (type == 'U') {
                        qty = uint(feed, 27);
                        price = uint(feed, 31);
                    } else if (type != 'D') {
                        qty = uint(feed, 19);
                        if (qty == 0 || qty > order.shares) throw new IOException("Reduction at " + frames);
                    }
                }
                long age = time - order.birth;
                String period = time < OPEN ? "pre" : time < CLOSE ? "regular" : time < CLOSE + 5 * SECOND ? "close5s" : "later";
                periods.get("day").apply(type, order, age, qty, price);
                periods.get(period).apply(type, order, age, qty, price);
                stocks[locate].apply(type, order, age, qty, price);
                if (time / SECOND == 57602) periods.get("16:00:02").apply(type, order, age, qty, price);
                if (time / SECOND == 57000) periods.get("15:50:00").apply(type, order, age, qty, price);
                if (order.birth < CLOSE && time >= CLOSE && time < CLOSE + 5 * SECOND) {
                    periods.get("close5sFromEarlier").apply(type, order, age, qty, price);
                }
                if (type == 'U') {
                    order.ref = feed.fields.getLong(19);
                    order.price = price;
                    order.shares = qty;
                    order.posted = time;
                    order.changes++;
                }
                if (type == 'X' || type == 'C' || type == 'E') {
                    order.shares -= qty;
                    if (type != 'X') order.filled = true;
                }
                if (order.first == 46644125 && names[locate].equals("CFA")) {
                    if (order.buy || order.filled || order.shares != 100) throw new IOException("Unexpected CFA chain");
                    example.println(frames + "," + type + "," + time + "," + order.ref + "," + order.price + "," + order.shares);
                }
                if (type == 'D' || order.shares == 0) {
                    order.next = free;
                    free = order;
                    live--;
                } else {
                    insert(order);
                    if (book != null) book.add(order);
                }
            }
            offsets.writeInt(Math.toIntExact(frames + 1));
        }
        var day = periods.get("day");
        if (frames != 846781990 || updates != 833317160 || live != 0 || day.starts != day.deletes + day.endExec + day.endCancel) {
            throw new IOException("Incomplete December 10 sample");
        }
        try (var out = new PrintWriter("chains.csv")) {
            Stats.header(out);
            periods.forEach((key, value) -> value.write(out, key));
        }
        try (var out = new PrintWriter("symbols.csv")) {
            Stats.header(out);
            for (int i = 0; i < names.length; i++) if (names[i] != null) stocks[i].write(out, names[i]);
        }
        try (var out = new PrintWriter("depth.csv")) {
            out.println("symbol,valid,skipped,top_shares,age100ms,age1s,age10s");
            sample.forEach((loc, b) -> out.printf("%s,%d,%d,%d,%d,%d,%d%n",
                    names[loc], b.valid, b.skipped, b.total, b.age100ms, b.age1s, b.age10s));
        }
    }

    public static void main(String[] args) throws IOException { new OrderLife().scan(); }
}
