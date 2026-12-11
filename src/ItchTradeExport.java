import com.sun.management.OperatingSystemMXBean;
import java.io.BufferedWriter;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStreamWriter;
import java.lang.management.ManagementFactory;
import java.nio.ByteBuffer;
import java.nio.channels.Channels;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.util.HashMap;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.zip.GZIPInputStream;

/** Exports an entire Nasdaq ITCH session's published trades in source order. */
public final class ItchTradeExport {
    private static final int LOCATES = 65_536;
    private static final long U32 = 0xFFFFFFFFL;

    enum Mode { reference, primitive, pipeline, rapidgzip, sharded, shardedRapidgzip }

    private interface Orders {
        boolean add(long ref, long priceAndQuantity);
        long remove(long ref);
        long reduce(long ref, long quantity);
    }

    private static final class BoxedOrders implements Orders {
        private final HashMap<Long, Long> entries = new HashMap<>();
        public boolean add(long ref, long state) { return entries.putIfAbsent(ref, state) == null; }

        public long remove(long ref) {
            Long previous = entries.remove(ref);
            return previous == null ? 0 : previous;
        }

        public long reduce(long ref, long quantity) {
            long previous = entries.getOrDefault(ref, 0L);
            if (previous == 0) return 0;
            long remaining = remaining(previous, quantity);
            if (remaining == 0) entries.remove(ref);
            else entries.put(ref, (previous & ~U32) | remaining);
            return previous;
        }
    }

    /** Linear-probed primitive map with backshift deletion. Zero is the empty reference. */
    private static final class PrimitiveOrders implements Orders {
        private long[] refs = new long[16];
        private long[] states = new long[16];
        private int size;

        private int slot(long ref) {
            int mask = refs.length - 1;
            int index = home(ref, mask);
            while (refs[index] != 0 && refs[index] != ref) index = (index + 1) & mask;
            return index;
        }

        private static int home(long ref, int mask) {
            ref ^= ref >>> 33;
            ref *= 0xff51afd7ed558ccdL;
            return (int) (ref ^ (ref >>> 33)) & mask;
        }

        public boolean add(long ref, long state) {
            int index = slot(ref);
            if (refs[index] != 0) return false;
            if (size + 1 > refs.length * 3 / 4) {
                grow();
                index = slot(ref);
            }
            size++;
            refs[index] = ref;
            states[index] = state;
            return true;
        }

        public long remove(long ref) {
            int index = slot(ref);
            long previous = states[index];
            if (previous != 0) deleteSlot(index);
            return previous;
        }

        public long reduce(long ref, long quantity) {
            int index = slot(ref);
            long previous = states[index];
            if (previous == 0) return 0;
            long remaining = remaining(previous, quantity);
            if (remaining == 0) deleteSlot(index);
            else states[index] = (previous & ~U32) | remaining;
            return previous;
        }

        private void deleteSlot(int hole) {
            int mask = refs.length - 1;
            for (int cursor = (hole + 1) & mask; refs[cursor] != 0; cursor = (cursor + 1) & mask) {
                int home = home(refs[cursor], mask);
                if (((cursor - home) & mask) > ((hole - home) & mask)) {
                    refs[hole] = refs[cursor];
                    states[hole] = states[cursor];
                    hole = cursor;
                }
            }
            refs[hole] = 0;
            states[hole] = 0;
            size--;
        }

        private void grow() {
            var oldRefs = refs;
            var oldStates = states;
            refs = new long[oldRefs.length * 2];
            states = new long[refs.length];
            for (int i = 0; i < oldRefs.length; i++) {
                if (oldRefs[i] == 0) continue;
                int index = slot(oldRefs[i]);
                refs[index] = oldRefs[i];
                states[index] = oldStates[i];
            }
        }
    }

    /** Bounded producer/consumer pipe. The producer owns gzip and recycles decoded buffers. */
    private static final class Prefetch extends InputStream {
        private record Block(byte[] bytes, int size, IOException error) {}
        private static final int BLOCK_SIZE = 1 << 20;
        private final ArrayBlockingQueue<byte[]> free = new ArrayBlockingQueue<>(8);
        private final ArrayBlockingQueue<Block> ready = new ArrayBlockingQueue<>(8);
        private final GZIPInputStream gzip;
        private final Thread worker;
        private Block current;
        private int offset;
        private boolean eof;

        Prefetch(Path path) throws IOException {
            var raw = Files.newInputStream(path);
            try {
                gzip = new GZIPInputStream(raw, 1 << 18);
            } catch (IOException ex) {
                raw.close();
                throw ex;
            }
            for (int i = 0; i < 8; i++) free.add(new byte[BLOCK_SIZE]);
            worker = Thread.ofPlatform().name("itch-gzip").daemon().start(this::inflate);
        }

        private void inflate() {
            try (gzip) {
                for (;;) {
                    byte[] data = free.take();
                    int count = gzip.readNBytes(data, 0, data.length);
                    ready.put(new Block(data, count, null));
                    if (count == 0) return;
                }
            } catch (IOException ex) {
                try {
                    ready.put(new Block(null, 0, ex));
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                }
            } catch (InterruptedException ex) {
                Thread.currentThread().interrupt();
            }
        }

        private boolean hasData() throws IOException {
            if (eof) return false;
            if (current != null && offset < current.size) return true;
            if (current != null) free.add(current.bytes);
            try {
                current = ready.take();
            } catch (InterruptedException ex) {
                Thread.currentThread().interrupt();
                throw new IOException("Inflate reader interrupted", ex);
            }
            if (current.error != null) throw current.error;
            offset = 0;
            eof = current.size == 0;
            return !eof;
        }

        @Override public int read() throws IOException {
            return hasData() ? current.bytes[offset++] & 0xff : -1;
        }

        @Override public int read(byte[] target, int start, int size) throws IOException {
            if (size == 0) return 0;
            if (!hasData()) return -1;
            int count = Math.min(size, current.size - offset);
            System.arraycopy(current.bytes, offset, target, start, count);
            offset += count;
            return count;
        }

        @Override public void close() {
            worker.interrupt();
        }
    }

    private final Mode mode;
    private final Orders[] orders = new Orders[LOCATES];
    private final String[] symbols = new String[LOCATES];
    private final StringBuilder line = new StringBuilder(128);
    private long frames, prints, shares, crosses, crossShares, broken;
    private final long[] kinds = new long[128];

    ItchTradeExport(Mode mode) { this.mode = mode; }

    public static void main(String[] args) throws IOException {
        if (args.length < 3) throw usage();
        Mode mode = Mode.valueOf(args[2]);
        boolean external = mode == Mode.rapidgzip || mode == Mode.shardedRapidgzip;
        boolean sharded = mode == Mode.sharded || mode == Mode.shardedRapidgzip;
        int expected = 3 + (external ? 2 : 0) + (sharded ? 1 : 0);
        if (args.length != expected) throw usage();
        int threads = external ? Integer.parseInt(args[4]) : 0;
        int workers = sharded ? Integer.parseInt(args[expected - 1]) : 0;
        if ((external && threads <= 0) || (sharded && (workers <= 0 || workers > ItchTradeShards.SHARDS))) throw usage();
        Path source = Path.of(args[0]);
        Path dest = Path.of(args[1]);
        Files.createDirectory(dest);
        new ItchTradeExport(mode).export(source, dest, external ? args[3] : null, threads, workers);
    }

    private static IllegalArgumentException usage() {
        return new IllegalArgumentException("Usage: ItchTradeExport archive.gz new-output-directory "
                + "reference|primitive|pipeline, rapidgzip executable threads, sharded workers, "
                + "or shardedRapidgzip executable decoder-threads workers");
    }

    private void export(Path source, Path dest, String decoder, int threads, int workers) throws IOException {
        Path staged = dest.resolve("trades.csv.part");
        Path committed = dest.resolve("trades.csv");
        var os = (OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
        long cpuStart = os.getProcessCpuTime();
        long started = System.nanoTime();
        long parsed, synced;
        Process child = decoder == null ? null : new ProcessBuilder(decoder, "-d", "-c", "--verify",
                "-P", Integer.toString(threads), "--", source.toString()).redirectError(ProcessBuilder.Redirect.INHERIT).start();
        try (var file = FileChannel.open(staged, StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE);
             var output = new BufferedWriter(new OutputStreamWriter(Channels.newOutputStream(file),
                     StandardCharsets.US_ASCII), 1 << 20)) {
            output.write("file_ordinal,event_ns_et,stock_locate,symbol,message,order_ref,match_number,price_x10000,shares,cross_type\n");
            if (workers > 0) {
                try (InputStream decoded = child == null ? new Prefetch(source) : child.getInputStream()) {
                    frames = ItchTradeShards.scan(decoded, output, workers, this);
                }
            } else {
                try (var feed = openFeed(source, child)) {
                    scan(feed, output);
                }
            }
            verifyDecoder(child);
            output.flush();
            parsed = System.nanoTime();
            file.force(true);
            synced = System.nanoTime();
        } finally {
            if (child != null && child.isAlive()) child.destroyForcibly();
        }
        Files.move(staged, committed, StandardCopyOption.ATOMIC_MOVE);
        long finished = System.nanoTime();
        long cpus = os.getProcessCpuTime() - cpuStart;
        Files.writeString(dest.resolve("summary.json"), """
                {
                  "status":"PASS","mode":"%s","archive_bytes":%d,"frames":%d,
                  "print_rows":%d,"published_shares":%d,"auction_print_rows":%d,"auction_shares":%d,"trade_break_rows":%d,
                  "prints_by_message":{"E":%d,"C":%d,"P":%d,"Q":%d},
                  "csv_bytes":%d,"scan_and_buffered_write_ns":%d,"file_force_ns":%d,
                  "wall_ns":%d,"java_cpu_ns":%d,"cpu_count":%d,"max_heap_bytes":%d,"external_decoder_threads":%d,"state_workers":%d
                }
                """.formatted(mode, Files.size(source), frames, prints, shares, crosses, crossShares, broken,
                kinds['E'], kinds['C'], kinds['P'], kinds['Q'], Files.size(committed), parsed - started,
                synced - parsed, finished - started, cpus, Runtime.getRuntime().availableProcessors(),
                Runtime.getRuntime().maxMemory(), threads, workers));
        System.out.printf("%s %,d frames, %,d prints, %.3f s%n", mode, frames, prints, (finished - started) / 1e9);
    }

    private ItchHistory.Feed openFeed(Path source, Process child) throws IOException {
        if (child != null) return new ItchHistory.Feed(child.getInputStream());
        if (mode == Mode.pipeline) return new ItchHistory.Feed(new Prefetch(source));
        return new ItchHistory.Feed(source);
    }

    private static void verifyDecoder(Process child) throws IOException {
        if (child == null) return;
        try {
            int status = child.waitFor();
            if (status != 0) throw new IOException("Parallel gzip decoder exited with status " + status);
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            throw new IOException("Interrupted while waiting for the parallel gzip decoder", ex);
        }
    }

    private void scan(ItchHistory.Feed feed, BufferedWriter output) throws IOException {
        var session = new Session();
        var frame = new Frame();
        for (char type; (type = feed.nextOrEof()) != 0; ) {
            frame.move(feed.fields, 0);
            session.accept(frame, type);
            String row = process(frame, type, session.frames);
            if (row != null) output.write(row);
        }
        session.finish();
        frames = session.frames;
    }

    static final class Frame {
        private ByteBuffer data;
        private int start;

        void move(ByteBuffer bytes, int offset) {
            data = bytes;
            start = offset;
        }

        char code(int offset) { return (char) (data.get(start + offset) & 255); }
        long unsignedInt(int offset) { return Integer.toUnsignedLong(data.getInt(start + offset)); }
        long signedLong(int offset) { return data.getLong(start + offset); }
        long time() { return signedLong(3) & 0xFFFFFFFFFFFFL; }
        int locate() { return Short.toUnsignedInt(data.getShort(start + 1)); }
        String symbol() {
            return new String(data.array(), start + 11, 8, StandardCharsets.US_ASCII).stripTrailing();
        }
    }

    static final class Session {
        long frames;
        private boolean begun, ended;
        private long previous = -1;

        void accept(Frame frame, char type) throws IOException {
            frames++;
            long time = frame.time();
            if (type == 'S' && frame.code(11) == 'O' && frames == 1) begun = true;
            if (!begun || ended || time < previous) throw new IOException("Invalid archive sequence at frame " + frames);
            previous = time;
            if (type == 'S' && frame.code(11) == 'C') ended = true;
        }

        void finish() throws IOException {
            if (!ended) throw new IOException("Missing End of Messages after frame " + frames);
        }
    }

    static boolean hasStateOrTape(char type) {
        return type == 'R' || ItchHistory.isBookUpdate(type) || type == 'P' || type == 'Q' || type == 'B';
    }

    String process(Frame frame, char type, long ordinal) throws IOException {
        frames = ordinal;
        if (type == 'R') symbols[frame.locate()] = frame.symbol();
        else if (ItchHistory.isBookUpdate(type)) return state(frame, type);
        else if (type == 'P') return emit(frame, 'P', 0, frame.signedLong(36),
                frame.unsignedInt(32), frame.unsignedInt(20), ' ');
        else if (type == 'Q') return emit(frame, 'Q', 0, frame.signedLong(31),
                frame.unsignedInt(27), frame.signedLong(11), frame.code(39));
        else if (type == 'B') return emit(frame, 'B', 0, frame.signedLong(11), 0, 0, ' ');
        return null;
    }

    void addTotals(ItchTradeExport shard) {
        prints += shard.prints;
        shares += shard.shares;
        crosses += shard.crosses;
        crossShares += shard.crossShares;
        broken += shard.broken;
        for (int i = 0; i < kinds.length; i++) kinds[i] += shard.kinds[i];
    }

    private String state(Frame frame, char type) throws IOException {
        int locate = frame.locate();
        var book = orders[locate];
        if (book == null) {
            if (symbols[locate] == null) throw error("missing stock directory");
            book = mode == Mode.reference ? new BoxedOrders() : new PrimitiveOrders();
            orders[locate] = book;
        }
        long ref = frame.signedLong(11);
        if (type == 'A' || type == 'F') {
            add(book, ref, frame.unsignedInt(32), frame.unsignedInt(20));
        } else if (type == 'D' || type == 'U') {
            if (book.remove(ref) == 0) throw error("missing order " + ref);
            if (type == 'U') add(book, frame.signedLong(19), frame.unsignedInt(31), frame.unsignedInt(27));
        } else {
            long qty = frame.unsignedInt(19);
            long stored;
            try {
                stored = book.reduce(ref, qty);
            } catch (IllegalArgumentException ex) {
                throw error("invalid reduction");
            }
            if (stored == 0) throw error("missing order " + ref);
            if (type == 'C' && frame.code(31) != 'Y' && frame.code(31) != 'N') {
                throw error("invalid printable flag");
            }
            if (type == 'E' || (type == 'C' && frame.code(31) == 'Y')) {
                long price = type == 'E' ? stored >>> 32 : frame.unsignedInt(32);
                return emit(frame, type, ref, frame.signedLong(23), price, qty, ' ');
            }
        }
        return null;
    }

    private void add(Orders book, long ref, long price, long qty) throws IOException {
        if (ref == 0 || qty == 0 || !book.add(ref, (price << 32) | qty)) throw error("invalid add " + ref);
    }

    private static long remaining(long state, long quantity) {
        long result = (state & U32) - quantity;
        if (quantity == 0 || result < 0) throw new IllegalArgumentException("Invalid reduction");
        return result;
    }

    private String emit(Frame frame, char type, long ref, long match, long price,
                        long quantity, char cross) throws IOException {
        if (type == 'Q' && quantity == 0) return null;
        int locate = frame.locate();
        if (symbols[locate] == null || quantity < 0) throw error("invalid trade fields");
        if (type == 'B') {
            broken++;
        } else {
            prints++;
            shares += quantity;
            kinds[type]++;
            if (type == 'Q') {
                crosses++;
                crossShares += quantity;
            }
        }
        line.setLength(0);
        line.append(frames).append(',').append(frame.time()).append(',').append(locate)
                .append(',').append(symbols[locate]).append(',').append(type).append(',');
        if (ref != 0) line.append(Long.toUnsignedString(ref));
        line.append(',').append(Long.toUnsignedString(match)).append(',');
        if (type == 'B') line.append(',');
        else line.append(price).append(',').append(quantity);
        line.append(',');
        if (cross != ' ') line.append(cross);
        return line.append('\n').toString();
    }

    private IOException error(String text) { return new IOException("From frame " + frames + ": " + text); }
}
