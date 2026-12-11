import java.io.BufferedWriter;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.Executors;

/** Processes independent per-locate order state while retaining exact tape order. */
final class ItchTradeShards {
    static final int SHARDS = 32;
    private static final int BATCH_BYTES = 4 << 20;
    private static final int IN_FLIGHT = 4;
    private static final int MIN_FRAME = 13;
    private static final int MAX_PAYLOAD = 256;

    private static final class Batch {
        final byte[] data = new byte[BATCH_BYTES];
        final ByteBuffer buffer = ByteBuffer.wrap(data);
        final int[] offsets = new int[BATCH_BYTES / MIN_FRAME + 1];
        final int[] next = new int[offsets.length];
        final int[] heads = new int[SHARDS];
        final int[] tails = new int[SHARDS];
        final String[] rows = new String[offsets.length];
        final CompletableFuture<?>[] tasks = new CompletableFuture<?>[SHARDS];
        long before;
        int frames;

        void start(long ordinal) {
            before = ordinal;
            frames = 0;
            Arrays.fill(heads, -1);
            Arrays.fill(tasks, null);
        }

        void index(int offset, int shard) {
            offsets[frames] = offset;
            next[frames] = -1;
            if (heads[shard] < 0) heads[shard] = frames;
            else next[tails[shard]] = frames;
            tails[shard] = frames;
        }

        void process(int shard, ItchTradeExport state) {
            var frame = new ItchTradeExport.Frame();
            for (int i = heads[shard]; i >= 0; i = next[i]) {
                frame.move(buffer, offsets[i]);
                try {
                    rows[i] = state.process(frame, frame.code(0), before + i + 1);
                } catch (IOException ex) {
                    throw new CompletionException(ex);
                }
            }
        }

        void write(BufferedWriter output) throws IOException {
            for (var task : tasks) {
                if (task == null) continue;
                try {
                    task.join();
                } catch (CompletionException ex) {
                    if (ex.getCause() instanceof IOException io) throw io;
                    throw ex;
                }
            }
            for (int i = 0; i < frames; i++) {
                if (rows[i] != null) {
                    output.write(rows[i]);
                    rows[i] = null;
                }
            }
        }
    }

    private static final class Framer {
        private final InputStream source;
        private final byte[] carry = new byte[MAX_PAYLOAD + 2];
        private final ItchTradeExport.Session session = new ItchTradeExport.Session();
        private final ItchTradeExport.Frame frame = new ItchTradeExport.Frame();
        private int carried;
        private boolean eof;

        Framer(InputStream source) { this.source = source; }

        boolean read(Batch batch) throws IOException {
            if (eof) return false;
            batch.start(session.frames);
            System.arraycopy(carry, 0, batch.data, 0, carried);
            int limit = carried + source.readNBytes(batch.data, carried, batch.data.length - carried);
            eof = limit < batch.data.length;
            int pos = 0;
            while (limit - pos >= 2) {
                int size = Short.toUnsignedInt(batch.buffer.getShort(pos));
                if (size < MIN_FRAME - 2 || size > MAX_PAYLOAD) throw new IOException("Invalid ITCH payload length");
                if (limit - pos < size + 2) break;
                int offset = pos + 2;
                frame.move(batch.buffer, offset);
                char type = frame.code(0);
                ItchHistory.validateLength(type, size);
                session.accept(frame, type);
                if (ItchTradeExport.hasStateOrTape(type)) batch.index(offset, frame.locate() & (SHARDS - 1));
                batch.frames++;
                pos = offset + size;
            }
            carried = limit - pos;
            if (eof) {
                if (carried != 0) throw new EOFException("Truncated ITCH frame at end of archive");
                session.finish();
            } else {
                System.arraycopy(batch.data, pos, carry, 0, carried);
            }
            return batch.frames != 0;
        }
    }

    static long scan(InputStream decoded, BufferedWriter output, int workers, ItchTradeExport totals) throws IOException {
        var framer = new Framer(decoded);
        var states = new ItchTradeExport[SHARDS];
        var tails = new CompletableFuture<?>[SHARDS];
        for (int i = 0; i < SHARDS; i++) states[i] = new ItchTradeExport(ItchTradeExport.Mode.primitive);
        var pending = new ArrayDeque<Batch>();
        var pool = Executors.newFixedThreadPool(workers, Thread.ofPlatform().name("itch-orders-", 0).factory());
        try (pool) {
            for (;;) {
                Batch batch = pending.size() == IN_FLIGHT ? pending.removeFirst() : new Batch();
                if (batch.frames != 0) batch.write(output);
                if (!framer.read(batch)) break;
                pending.addLast(batch);
                for (int shard = 0; shard < SHARDS; shard++) {
                    if (batch.heads[shard] < 0) continue;
                    int index = shard;
                    Runnable job = () -> batch.process(index, states[index]);
                    var tail = tails[index];
                    var task = tail == null ? CompletableFuture.runAsync(job, pool) : tail.thenRunAsync(job, pool);
                    batch.tasks[index] = task;
                    tails[index] = task;
                }
            }
            while (!pending.isEmpty()) pending.removeFirst().write(output);
        }
        for (var shard : states) totals.addTotals(shard);
        return framer.session.frames;
    }
}
