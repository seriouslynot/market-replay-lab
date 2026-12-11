import java.io.*;
import java.nio.file.Path;
import java.time.LocalTime;
import java.util.*;
import java.util.zip.GZIPInputStream;

/** Independent checkpoint calculation for the S121025 AAPL opening evidence. */
final class OpeningArchiveReference {
    private static final long SECOND = 1_000_000_000L;
    private static final long START = LocalTime.parse("09:24:59").toNanoOfDay();
    private static final long OPEN = LocalTime.parse("09:30:00").toNanoOfDay();
    private static final long END = LocalTime.parse("09:30:05").toNanoOfDay();

    private record Order(char side, int price, long shares) {}
    private record Level(int price, long shares, long orderCount) {}

    public static void main(String[] args) throws IOException {
        var orders = new HashMap<Long, Order>();
        var totals = new long[(int) ((END - START) / SECOND)][3];
        var messageCounts = new TreeMap<Character, Integer>();
        int locate = -1;
        long ordinal = 0;
        long noiiOrdinal = 0, noiiTime = 0, noiiPaired = 0, noiiUnmatched = 0, noiiRef = 0;
        boolean seeded = false;
        try (var input = new DataInputStream(new BufferedInputStream(
                new GZIPInputStream(new FileInputStream(Path.of(args[0]).toFile()), 1 << 20), 1 << 20))) {
            byte[] frame = new byte[256];
            while (true) {
                int length = input.readUnsignedShort();
                input.readFully(frame, 0, length);
                ordinal++;
                char type = (char) frame[0];
                long stamp = unsigned(frame, 5, 6);
                if (stamp >= START && !seeded) {
                    System.out.printf("starting_orders=%d%n", orders.size());
                    checkpoint("start", orders);
                    seeded = true;
                }
                if (stamp >= END) break;
                int stock = (int) unsigned(frame, 1, 2);
                if (type == 'R' && new String(frame, 11, 8, java.nio.charset.StandardCharsets.US_ASCII).strip().equals("AAPL")) {
                    locate = stock;
                }
                if (type == 'S' && frame[11] == 'Q') {
                    System.out.printf("market_hours ordinal=%d time_ns=%d%n", ordinal, stamp);
                }
                if (stock != locate) continue;
                long[] bucket = stamp >= START ? totals[(int) ((stamp - START) / SECOND)] : null;
                if (bucket != null) messageCounts.merge(type, 1, Integer::sum);
                long id = unsigned(frame, 11, 8);
                switch (type) {
                    case 'A', 'F' -> orders.put(id, new Order((char) frame[19], (int) unsigned(frame, 32, 4),
                            unsigned(frame, 20, 4)));
                    case 'D' -> Objects.requireNonNull(orders.remove(id));
                    case 'U' -> {
                        Order previous = orders.remove(id);
                        orders.put(unsigned(frame, 19, 8), new Order(previous.side, (int) unsigned(frame, 31, 4),
                                unsigned(frame, 27, 4)));
                    }
                    case 'E', 'C', 'X' -> {
                        Order previous = orders.remove(id);
                        long quantity = unsigned(frame, 19, 4);
                        if (quantity > previous.shares) throw new IOException("Invalid reduction " + id);
                        if (quantity < previous.shares)
                            orders.put(id, new Order(previous.side, previous.price, previous.shares - quantity));
                        if (bucket != null && (type == 'E' || (type == 'C' && frame[31] == 'Y'))) bucket[1] += quantity;
                    }
                    case 'P' -> { if (bucket != null) bucket[1] += unsigned(frame, 20, 4); }
                    case 'I' -> {
                        if (bucket != null && frame[48] == 'O') {
                            noiiOrdinal = ordinal;
                            noiiTime = stamp;
                            noiiPaired = id;
                            noiiUnmatched = unsigned(frame, 19, 8);
                            noiiRef = unsigned(frame, 44, 4);
                        }
                    }
                    case 'Q' -> {
                        if (bucket != null) bucket[0] += id;
                        if (frame[39] == 'O' && bucket != null) {
                            System.out.printf("last_opening_noii ordinal=%d time_ns=%d paired=%d unmatched=%d price=%d%n",
                                    noiiOrdinal, noiiTime, noiiPaired, noiiUnmatched, noiiRef);
                            System.out.printf("opening_cross ordinal=%d time_ns=%d shares=%d price=%d match=%d%n",
                                    ordinal, stamp, id, unsigned(frame, 27, 4), unsigned(frame, 31, 8));
                            checkpoint("cross", orders);
                        }
                    }
                }
                if (bucket != null && "AFEXDUC".indexOf(type) >= 0) bucket[2]++;
            }
        }
        checkpoint("end", orders);
        System.out.printf("frames_scanned=%d messages=%s%n", ordinal, messageCounts);
        int openingSecond = (int) ((OPEN - START) / SECOND);
        System.out.println("opening_second=" + Arrays.toString(totals[openingSecond]));
        long[] sums = new long[3];
        int[] peak = new int[3];
        for (int i = 0; i < totals.length; i++) {
            for (int metric = 0; metric < sums.length; metric++) {
                sums[metric] += totals[i][metric];
                if (totals[i][metric] > totals[peak[metric]][metric]) peak[metric] = i;
            }
        }
        System.out.println("totals=" + Arrays.toString(sums));
        for (int metric = 0; metric < sums.length; metric++) {
            System.out.printf("peak metric=%d time_ns=%d value=%d%n", metric,
                    START + peak[metric] * SECOND, totals[peak[metric]][metric]);
        }
    }

    private static void checkpoint(String name, Map<Long, Order> orders) {
        var bids = new TreeMap<Integer, long[]>(Comparator.reverseOrder());
        var asks = new TreeMap<Integer, long[]>();
        for (Order order : orders.values()) {
            var level = (order.side == 'B' ? bids : asks).computeIfAbsent(order.price, price -> new long[2]);
            level[0] += order.shares;
            level[1]++;
        }
        System.out.printf("%s bids=%s asks=%s%n", name, levels(bids), levels(asks));
    }

    private static List<Level> levels(SortedMap<Integer, long[]> levels) {
        return levels.entrySet().stream().limit(5)
                .map(entry -> new Level(entry.getKey(), entry.getValue()[0], entry.getValue()[1])).toList();
    }

    private static long unsigned(byte[] data, int offset, int width) {
        long value = 0;
        for (int i = offset; i < offset + width; i++) value = (value << 8) | (data[i] & 255);
        return value;
    }
}
