import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalTime;
import java.util.ArrayList;
import java.util.BitSet;
import java.util.Comparator;
import java.util.Locale;
import java.util.zip.GZIPInputStream;

/** Profiles reported trade volume and visible order-book traffic on a Nasdaq ITCH session clock. */
public final class ItchHistory {
    private static final int LOCATES = 65_536;
    private static final long MILLION = 1_000_000;

    private record Stock(int locate, String symbol) {}
    private record Window(long start, long end, long bucketNanos) {
        int index(long time) { return Math.toIntExact((time - start) / bucketNanos); }
        int bucketCount() { return index(end); }
        String time(int index) { return LocalTime.ofNanoOfDay(start + index * bucketNanos).toString(); }
    }
    private static final class Totals {
        long shares, crossShares, trades, updates, breaks;
        final BitSet active = new BitSet();
    }
    static final class Feed implements AutoCloseable {
        private final DataInputStream input;
        private final InputStream decoded;
        private final byte[] block;
        private int offset, limit;
        int frameLength;
        final byte[] bytes = new byte[256];
        final ByteBuffer fields = ByteBuffer.wrap(bytes);

        Feed(Path path) throws IOException {
            decoded = null;
            block = null;
            var raw = Files.newInputStream(path);
            try {
                input = new DataInputStream(new BufferedInputStream(new GZIPInputStream(raw, 1 << 18), 1 << 18));
            } catch (IOException | RuntimeException exception) {
                raw.close();
                throw exception;
            }
        }

        Feed(InputStream decoded) {
            input = null;
            this.decoded = decoded;
            block = new byte[1 << 20];
        }

        char next() throws IOException {
            char type = nextOrEof();
            if (type == 0) throw new EOFException("No more ITCH frames");
            return type;
        }

        char nextOrEof() throws IOException {
            int length;
            if (decoded != null) {
                if (!fill(1)) return 0;
                if (!fill(2)) throw new EOFException("Truncated ITCH frame length");
                length = ((block[offset] & 0xFF) << 8) | (block[offset + 1] & 0xFF);
                offset += 2;
            } else {
                int high = input.read();
                if (high < 0) return 0;
                length = (high << 8) | input.readUnsignedByte();
            }
            if (length < 11 || length > bytes.length) throw new IOException("Invalid ITCH frame length " + length);
            if (decoded != null) {
                if (!fill(length)) throw new EOFException("Truncated ITCH frame payload");
                System.arraycopy(block, offset, bytes, 0, length);
                offset += length;
            } else {
                input.readFully(bytes, 0, length);
            }
            char type = (char) bytes[0];
            validateLength(type, length);
            frameLength = length;
            return type;
        }

        private boolean fill(int count) throws IOException {
            if (limit - offset >= count) return true;
            int carry = limit - offset;
            System.arraycopy(block, offset, block, 0, carry);
            offset = 0;
            limit = carry;
            while (limit < count) {
                int read = decoded.read(block, limit, block.length - limit);
                if (read < 0) return false;
                limit += read;
            }
            return true;
        }

        int locate() { return Short.toUnsignedInt(fields.getShort(1)); }
        long time() { return fields.getLong(3) & 0xFFFFFFFFFFFFL; }
        boolean isStock() { return bytes[26] == 'C' && bytes[29] == 'P' && bytes[33] == 'N'; }
        String symbol() { return new String(bytes, 11, 8, StandardCharsets.US_ASCII).stripTrailing(); }
        long shares(char type) {
            return switch (type) {
                case 'E' -> Integer.toUnsignedLong(fields.getInt(19));
                case 'C' -> bytes[31] == 'Y' ? Integer.toUnsignedLong(fields.getInt(19)) : 0;
                case 'P' -> Integer.toUnsignedLong(fields.getInt(20));
                case 'Q' -> fields.getLong(11);
                default -> 0;
            };
        }

        @Override public void close() throws IOException {
            if (decoded != null) decoded.close();
            else input.close();
        }
    }

    static void validateLength(char type, int length) throws IOException {
        int expected = switch (type) {
            case 'S' -> 12;
            case 'H' -> 25;
            case 'I' -> 50;
            case 'R' -> 39;
            case 'A' -> 36;
            case 'F' -> 40;
            case 'E' -> 31;
            case 'C' -> 36;
            case 'X' -> 23;
            case 'D' -> 19;
            case 'U' -> 35;
            case 'P' -> 44;
            case 'Q' -> 40;
            case 'B' -> 19;
            default -> length;
        };
        if (type == 0 || length != expected) throw new IOException("Invalid frame length " + length + " for " + type);
    }

    static boolean isBookUpdate(char type) {
        return switch (type) {
            case 'A', 'F', 'E', 'C', 'X', 'D', 'U' -> true;
            default -> false;
        };
    }

    public static void main(String[] args) throws IOException {
        if (args.length != 6) throw new IllegalArgumentException(
                "Usage: ItchHistory archive.gz output-dir start end stock-count bucket-ms");
        var archive = Path.of(args[0]);
        var output = Path.of(args[1]);
        var window = new Window(LocalTime.parse(args[2]).toNanoOfDay(), LocalTime.parse(args[3]).toNanoOfDay(),
                Math.multiplyExact(Long.parseLong(args[5]), MILLION));
        int stockCount = Integer.parseInt(args[4]);
        if (stockCount <= 0 || window.start >= window.end || window.bucketNanos <= 0
                || (window.end - window.start) % window.bucketNanos != 0 || window.bucketCount() > 100_000) {
            throw new IllegalArgumentException("Use a positive stock count and an aligned, bounded scan window");
        }
        var stocks = new Stock[LOCATES];
        var perStock = new Totals[LOCATES];
        scan(archive, window, (feed, type) -> {
            int locate = feed.locate();
            if (type == 'R' && feed.isStock()) {
                stocks[locate] = new Stock(locate, feed.symbol());
                perStock[locate] = new Totals();
            } else if (perStock[locate] != null && feed.time() >= window.start) {
                add(perStock[locate], feed, type);
            }
        });
        var ranking = new ArrayList<Stock>();
        for (Stock stock : stocks) {
            if (stock != null && perStock[stock.locate].shares > 0) ranking.add(stock);
        }
        ranking.sort(Comparator.<Stock>comparingLong(s -> perStock[s.locate].shares).reversed()
                .thenComparing(Stock::symbol));
        if (ranking.size() < stockCount) throw new IllegalStateException(
                "Only " + ranking.size() + " common stocks traded in this window; requested " + stockCount);

        var selected = new BitSet(LOCATES);
        for (var stock : ranking.subList(0, stockCount)) selected.set(stock.locate);
        var buckets = new Totals[window.bucketCount()];
        for (int i = 0; i < buckets.length; i++) buckets[i] = new Totals();
        scan(archive, window, (feed, type) -> {
            if (feed.time() >= window.start && type != 'R' && selected.get(feed.locate())) {
                Totals bucket = buckets[window.index(feed.time())];
                add(bucket, feed, type);
                if (isBookUpdate(type)) bucket.active.set(feed.locate());
            }
        });

        Files.createDirectories(output);
        try (var file = Files.newBufferedWriter(output.resolve("symbols.csv"))) {
            file.write("symbol,stock_locate,reported_shares,cross_shares,trade_prints,book_updates,trade_break_messages\n");
            for (var stock : ranking.subList(0, stockCount)) {
                var t = perStock[stock.locate];
                file.write("%s,%d,%d,%d,%d,%d,%d%n".formatted(
                        stock.symbol, stock.locate, t.shares, t.crossShares, t.trades, t.updates, t.breaks));
            }
        }
        try (var file = Files.newBufferedWriter(output.resolve("activity.csv"))) {
            file.write("time_et,reported_shares,cross_shares,trade_prints,book_updates,active_book_symbols,trade_break_messages\n");
            for (int i = 0; i < buckets.length; i++) {
                var t = buckets[i];
                file.write("%s,%d,%d,%d,%d,%d,%d%n".formatted(window.time(i), t.shares, t.crossShares,
                        t.trades, t.updates, t.active.cardinality(), t.breaks));
            }
        }
        System.out.printf(Locale.ROOT, "window=%s–%s ET candidates=%d selected=%d buckets=%d%n",
                args[2], args[3], ranking.size(), stockCount, buckets.length);
    }

    private static void add(Totals totals, Feed feed, char type) {
        long shares = feed.shares(type);
        totals.shares += shares;
        if (shares > 0) totals.trades++;
        if (type == 'Q') totals.crossShares += shares;
        if (isBookUpdate(type)) totals.updates++;
        if (type == 'B') totals.breaks++;
    }

    @FunctionalInterface
    private interface MessageConsumer { void accept(Feed feed, char type); }

    private static void scan(Path archive, Window window, MessageConsumer consumer) throws IOException {
        long watermark = 0;
        long regressions = 0;
        try (var feed = new Feed(archive)) {
            while (true) {
                char type = feed.next();
                long time = feed.time();
                if (time >= window.end) break;
                if (time < watermark) regressions++;
                watermark = Math.max(time, watermark);
                consumer.accept(feed, type);
            }
        } catch (EOFException exception) {
            throw new EOFException("Archive ended before requested window end. Last exchange timestamp "
                    + LocalTime.ofNanoOfDay(watermark) + " ET.");
        }
        System.out.printf(Locale.ROOT, "scan_complete=true last_before_end=%s timestamp_regressions=%d%n",
                LocalTime.ofNanoOfDay(watermark), regressions);
    }
}
