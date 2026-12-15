import java.io.*;
import java.nio.ByteBuffer;
import java.nio.file.*;
import java.time.LocalTime;
import java.util.Arrays;

/** Build three reusable display-only seeds and lossless source slices in a single archive scan. */
public final class ItchWindowCache {
    static final long SECOND = 1_000_000_000L;
    static final int LEAD = 30;
    static final int[] START = {34200, 52380, 57300};
    static final String[] LABEL = {"open", "middle", "close"};
    private final byte[][] directory = new byte[65536][], states = new byte[65536][];
    private static final class Order {
        long ref;
        int price, shares, locate;
        byte side;
        Order next;
    }
    private final Order[] table = new Order[1 << 24];
    private Order free;
    private int live;
    private int slot(long ref) { return (int)((ref * 0x9E3779B97F4A7C15L) >>> 40); }
    private void apply(ItchHistory.Feed f, char type) throws IOException {
        int locate = f.locate();
        if (type == 'R') {
            if (directory[locate] != null) throw new IOException("Repeated directory");
            directory[locate] = Arrays.copyOf(f.bytes, f.frameLength);
        }
        if (type == 'H') states[locate] = Arrays.copyOf(f.bytes, f.frameLength);
        if (!ItchHistory.isBookUpdate(type)) return;
        var b = f.fields;
        long ref = b.getLong(11);
        Order o;
        if (type == 'A' || type == 'F') {
            if (free == null) o = new Order();
            else { o = free; free = o.next; }
            o.locate = locate;
            o.side = f.bytes[19];
            o.ref = ref;
            o.price = b.getInt(32);
            o.shares = b.getInt(20);
            live++;
        } else {
            int h = slot(ref);
            Order previous = null;
            o = table[h];
            while (o != null && o.ref != ref) { previous = o; o = o.next; }
            if (o == null || o.locate != locate) throw new IOException("Unknown reference " + ref);
            if (type != 'D' && type != 'U') {
                int quantity = b.getInt(19);
                if (quantity == 0 || Integer.compareUnsigned(quantity, o.shares) > 0) throw new IOException("Invalid quantity");
                o.shares -= quantity;
                if (o.shares != 0) return;
            }
            if (previous == null) table[h] = o.next;
            else previous.next = o.next;
            if (type != 'U') { o.next = free; free = o; live--; return; }
            o.ref = b.getLong(19);
            o.price = b.getInt(31);
            o.shares = b.getInt(27);
        }
        int h = slot(o.ref);
        for (Order item = table[h]; item != null; item = item.next)
            if (item.ref == o.ref) throw new IOException("Duplicate reference");
        o.next = table[h]; table[h] = o;
    }
    private static DataOutputStream create(Path file) throws IOException {
        return new DataOutputStream(new BufferedOutputStream(Files.newOutputStream(file, StandardOpenOption.CREATE_NEW), 1<<20));
    }
    private static void write(DataOutputStream out, byte[] payload, int size) throws IOException {
        out.writeShort(size);
        out.write(payload, 0, size);
    }
    private void seed(Path path) throws IOException {
        // Synthetic adds encode only visible remaining size. They never enter measured input.
        var row = ByteBuffer.allocate(36);
        row.put(0,(byte)'A');
        try (var out = create(path)) {
            for (int k = 0; k < directory.length; k++) if (directory[k] != null) {
                write(out, directory[k], directory[k].length);
                if (states[k] != null) write(out, states[k], states[k].length);
            }
            for (Order head : table) for (Order o = head; o != null; o = o.next) {
                row.putShort(1,(short)o.locate).putLong(11,o.ref).put(19,o.side).putInt(20,o.shares).putInt(32,o.price);
                System.arraycopy(directory[o.locate],11,row.array(),24,8);
                write(out,row.array(),36);
            }
        }
    }
    void extract(Path dir) throws IOException {
        Files.createDirectory(dir);
        var session = new ItchTradeExport.Session();
        var frame = new ItchTradeExport.Frame();
        int i=0;
        long startNanos=System.nanoTime();
        try (var f = new ItchHistory.Feed(System.in);
             var csv = new PrintWriter(Files.newBufferedWriter(dir.resolve("index.csv")))) {
            csv.println("slice,start_et,lead_s,live_orders,first_ordinal,exclusive_ordinal,book_updates");
            char type = f.next();
            for (int start : START) {
                while (f.time() < (start-LEAD)*SECOND) {
                    frame.move(f.fields,0); session.accept(frame,type); apply(f,type); type=f.next();
                }
                int size=live;
                long first=session.frames+1, updates=0;
                seed(dir.resolve(LABEL[i]+".seed"));
                try (var out = create(dir.resolve(LABEL[i]+".frames"))) {
                    while (f.time() < (start+600)*SECOND) {
                        frame.move(f.fields,0); session.accept(frame,type);
                        if (f.time() >= start*SECOND && ItchHistory.isBookUpdate(type)) updates++;
                        write(out,f.bytes,f.frameLength);
                        apply(f,type);
                        type=f.next();
                    }
                }
                csv.printf("%s,%s,%d,%d,%d,%d,%d%n",LABEL[i],LocalTime.ofSecondOfDay(start),LEAD,size,first,session.frames+1,updates);
                csv.flush();
                System.err.println(LABEL[i++]+" ready after "+(System.nanoTime()-startNanos)/1e9+"s");
            }
            while (type != 0) {
                frame.move(f.fields,0); session.accept(frame,type); apply(f,type); type=f.nextOrEof();
            }
            session.finish();
            if (live != 0 || session.frames != 846781990L || csv.checkError()) throw new IOException("Incomplete session");
        }
        Files.writeString(dir.resolve("complete"),Long.toString(session.frames));
    }
    public static void main(String[] args) throws IOException { new ItchWindowCache().extract(Path.of(args[0])); }
}
