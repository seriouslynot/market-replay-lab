import java.io.BufferedOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.PrintWriter;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

/** Join journal rows to the original source ordinal. Scratch outputs stay local. */
public class JournalLoad {
    private static byte[] types;
    private static int[] offsets;
    private static final Map<String, Integer> ids = new HashMap<>();
    private static final String[] symbols = new String[12114];

    static class Group {
        long cancels, bytes, frames, paired, groupBytes, multi;
    }

    static class Worker {
        final int id;
        final Group[] groups = new Group[128];
        final int[] rows = new int[symbols.length], bytes = new int[symbols.length];
        final int[] touched = new int[symbols.length];
        int second, active, last;
        long records, cancels, places, cancelBytes, size, frameBytes;

        Worker(int id) {
            this.id = id;
            for (int i = 0; i < groups.length; i++) groups[i] = new Group();
        }

        void flushFrame() {
            if (cancels > 0) {
                Group group = groups[types[last]];
                group.cancels += cancels;
                group.bytes += cancelBytes;
                group.frames++;
                if (cancels > 1) group.multi++;
                if (places > 0) group.paired++;
                group.groupBytes += frameBytes;
            }
            places = cancels = cancelBytes = frameBytes = 0;
        }

        void flushSecond(DataOutputStream out) throws IOException {
            for (int i = 0; i < active; i++) {
                int symbol = touched[i];
                out.writeInt(second);
                out.writeInt(symbol);
                out.writeInt(rows[symbol]);
                out.writeInt(bytes[symbol]);
                rows[symbol] = bytes[symbol] = 0;
            }
            active = 0;
        }

        void scan(Path file) throws IOException {
            try (var in = Files.newBufferedReader(file);
                 var out = new DataOutputStream(new BufferedOutputStream(
                         Files.newOutputStream(Path.of("load-" + id + ".bin")), 1 << 20));
                 var example = Files.newBufferedWriter(Path.of("cfa-" + id + ".tsv"))) {
                for (String line; (line = in.readLine()) != null;) {
                    int nameEnd = line.indexOf('\t');
                    int start = line.indexOf('\t', nameEnd + 1) + 1;
                    int end = line.indexOf('\t', start);
                    int frame = Integer.parseInt(line, start, end, 10);
                    if (frame <= 0 || frame < last || frame >= types.length) throw new IOException("Bad source ordinal");
                    if (frame != last) flushFrame();
                    last = frame;
                    if (frame >= offsets[second + 1]) {
                        flushSecond(out);
                        while (frame >= offsets[second + 1]) second++;
                    }
                    String name = line.substring(0, nameEnd);
                    int symbol = ids.get(name);
                    if (rows[symbol]++ == 0) touched[active++] = symbol;
                    int length = line.length() + 1;
                    bytes[symbol] = Math.addExact(bytes[symbol], length);
                    if (name.equals("CFA")) {
                        example.write(line);
                        example.newLine();
                    }
                    char command = line.charAt(line.indexOf('|', end) + 1);
                    if (command == 'C') {
                        cancels++;
                        cancelBytes += length;
                    }
                    if (command == 'P') places++;
                    frameBytes += length;
                    records++;
                    size += length;
                }
                flushFrame();
                flushSecond(out);
            }
            if (size != Files.size(file)) throw new IOException("Expected ASCII rows with LF terminators");
        }
    }

    public static void main(String[] args) throws Exception {
        types = Files.readAllBytes(Path.of("types.bin"));
        var index = ByteBuffer.wrap(Files.readAllBytes(Path.of("offsets.bin"))).asIntBuffer();
        offsets = new int[index.remaining()];
        index.get(offsets);
        if (types.length != 846781991 || offsets[offsets.length - 1] != types.length) {
            throw new IOException("Unexpected source length");
        }
        try (var input = Files.newBufferedReader(Path.of("symbols.csv"))) {
            input.readLine();
            for (String line; (line = input.readLine()) != null;) {
                String symbol = line.substring(0, line.indexOf(','));
                symbols[ids.size()] = symbol;
                ids.put(symbol, ids.size());
            }
        }
        if (ids.size() != symbols.length) throw new IOException("Symbol count differs");
        var tasks = new ArrayList<Future<Worker>>();
        try (var pool = Executors.newFixedThreadPool(4)) {
            for (int i = 0; i < 8; i++) {
                var worker = new Worker(i);
                Path path = Path.of(args[0], "worker-" + i + ".journal");
                tasks.add(pool.submit(() -> {
                    worker.scan(path);
                    System.err.println(path + " rows " + worker.records);
                    return worker;
                }));
            }
        }
        long count = 0, size = 0;
        try (var out = new PrintWriter("cancel-origins.csv")) {
            out.println("worker,source,cancels,cancelBytes,distinctFrames,framesWithPlacements,multiCancelFrames,allBytesOnTheseFrames");
            for (var task : tasks) {
                var w = task.get();
                count += w.records;
                size += w.size;
                for (int j = 0; j < w.groups.length; j++) {
                    var g = w.groups[j];
                    if (g.cancels != 0) out.printf("%d,%c,%d,%d,%d,%d,%d,%d%n",
                            w.id, (char) j, g.cancels, g.bytes, g.frames, g.paired, g.multi, g.groupBytes);
                }
            }
        }
        if (count != 1055115457L || size != 82521424051L) throw new IOException("Journal totals differ");
    }
}
