import java.io.BufferedWriter;
import java.io.EOFException;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalTime;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;

/** Exports a bounded single-symbol ITCH 5.0 window. File ordinals are not transport sequence numbers. */
public final class ItchWindow {
    private record Resting(char side, long price, long remaining, long priority) {}
    private final Map<Long, Resting> open = new HashMap<>();
    private final HashSet<Long> ordersSeen = new HashSet<>();
    private final HashSet<Long> matchesSeen = new HashSet<>();
    private String systemEvent, tradingAction, openingImbalance, openingCross;
    private long frames, warmBookEvents, inputEvents, skipped;

    public static void main(String[] args) throws IOException {
        boolean includeSession = args.length == 6 && args[5].equals("--session");
        if ((args.length != 5 && !includeSession) || !args[2].matches("[A-Z0-9.]{1,8}")) {
            throw new IllegalArgumentException("Usage: ItchWindow archive.gz output symbol start-et end-et [--session]");
        }
        long start = LocalTime.parse(args[3]).toNanoOfDay();
        long end = LocalTime.parse(args[4]).toNanoOfDay();
        if (start >= end) throw new IllegalArgumentException("Window must have a positive duration");
        new ItchWindow().export(Path.of(args[0]), Path.of(args[1]), args[2], start, end, includeSession);
    }

    private void export(Path raw, Path output, String symbol, long start, long end, boolean includeSession) throws IOException {
        int locate = -1;
        long last = -1;
        boolean seeded = false;
        try (var feed = new ItchHistory.Feed(raw);
             var events = Files.newBufferedWriter(output.resolve("events.jsonl"))) {
            while (true) {
                char type = feed.next();
                frames++;
                long time = feed.time();
                if (time < last) throw gap("timestamp decreased", frames, time);
                last = time;
                if (locate < 0 && type == 'R' && feed.symbol().equals(symbol)) locate = feed.locate();
                if (time >= start && !seeded) {
                    if (locate < 0) throw gap("symbol absent from the stock directory", frames, time);
                    writeOpening(output);
                    if (includeSession) {
                        Files.writeString(output.resolve("session.json"), """
                                {"system":%s,"trading":%s,"imbalance":%s,"opening_cross":%s}
                                """.formatted(systemEvent, tradingAction, openingImbalance, openingCross));
                    }
                    seeded = true;
                }
                if (time >= end) break;
                if (feed.locate() != locate && !(includeSession && type == 'S' && feed.locate() == 0)) continue;
                if (time >= start) inputEvents++;
                switch (type) {
                    case 'A', 'F', 'X', 'D', 'U', 'E', 'C', 'P', 'Q', 'B' -> {
                        if (time < start && ItchHistory.isBookUpdate(type)) warmBookEvents++;
                        normalise(feed, type, time >= start ? events : null, includeSession);
                    }
                    case 'S', 'H', 'I' -> {
                        if (includeSession) sessionEvent(feed, type, time >= start ? events : null);
                        else if (time >= start) skipped++;
                    }
                    default -> { if (time >= start) skipped++; }
                }
            }
        } catch (EOFException error) {
            throw gap("archive ended before the requested exclusive boundary", frames, last);
        }
        if (inputEvents == skipped) throw gap("no supported events in the requested window", frames, last);
        Files.writeString(output.resolve("export.json"), """
                {"frames_scanned":%d,"symbol_locate":%d,"warmup_book_events":%d,"input_events":%d,                "effective_events":%d,"skipped_events":%d,"duplicates":0,"errors":0,"terminal_event_ns":%d}
                """.formatted(frames, locate, warmBookEvents, inputEvents, inputEvents - skipped, skipped, last));
    }

    private void writeOpening(Path output) throws IOException {
        var sorted = open.entrySet().stream().sorted(Map.Entry.comparingByKey(Long::compareUnsigned)).toList();
        try (var out = Files.newBufferedWriter(output.resolve("opening.tsv"))) {
            out.write("order_ref\tside\tprice_x10000\tremaining_shares\tfile_ordinal\n");
            for (var entry : sorted) {
                var order = entry.getValue();
                out.write("%s\t%c\t%d\t%d\t%d%n".formatted(Long.toUnsignedString(entry.getKey()),
                        order.side, order.price, order.remaining, order.priority));
            }
        }
    }

    private void normalise(ItchHistory.Feed feed, char type, BufferedWriter dest, boolean includeSession) throws IOException {
        var fields = feed.fields;
        long time = feed.time();
        Long ref = switch (type) { case 'P', 'Q', 'B' -> null; default -> fields.getLong(11); };
        Long replacement = type == 'U' ? fields.getLong(19) : null;
        Long match = switch (type) {
            case 'E', 'C' -> fields.getLong(23);
            case 'P' -> fields.getLong(36);
            case 'Q' -> fields.getLong(31);
            case 'B' -> fields.getLong(11);
            default -> null;
        };
        if (match != null && type != 'B' && !matchesSeen.add(match)) throw gap("duplicate match number", frames, time);
        Long sourcePrice = switch (type) {
            case 'A', 'F', 'P' -> uint(feed, 32);
            case 'U', 'Q' -> uint(feed, type == 'U' ? 31 : 27);
            case 'C' -> uint(feed, 32);
            default -> null;
        };
        Long quantity = switch (type) {
            case 'A', 'F', 'P' -> uint(feed, 20);
            case 'E', 'C', 'X' -> uint(feed, 19);
            case 'U' -> uint(feed, 27);
            case 'Q' -> fields.getLong(11);
            default -> null;
        };
        Resting before = ref == null ? null : open.get(ref);
        Resting after = null;
        if (type == 'A' || type == 'F') {
            char side = (char) feed.bytes[19];
            if (side != 'B' && side != 'S') throw gap("invalid displayed side", frames, time);
            after = add(ref, side, sourcePrice, quantity, time);
        } else if (ItchHistory.isBookUpdate(type)) {
            if (before == null) throw gap("displayed order reference is missing: " + ref, frames, time);
            if (type == 'D' || type == 'U') {
                open.remove(ref);
                if (type == 'U') after = add(replacement, before.side, sourcePrice, quantity, time);
            } else {
                if (quantity <= 0 || quantity > before.remaining) throw gap("invalid reduction for " + ref, frames, time);
                long remaining = before.remaining - quantity;
                if (remaining == 0) open.remove(ref);
                else {
                    after = new Resting(before.side, before.price, remaining, before.priority);
                    open.put(ref, after);
                }
            }
        }
        boolean captureOpeningCross = includeSession && type == 'Q' && feed.bytes[39] == 'O';
        if (dest == null && !captureOpeningCross) return;
        boolean execution = type == 'E' || type == 'C' || type == 'P' || type == 'Q';
        Long tradePrice = type == 'E' ? Long.valueOf(before.price) : execution ? sourcePrice : null;
        String priceBasis = type == 'E' ? "\"resting_order\"" : execution ? "\"wire\"" : "null";
        Boolean printable = switch (type) {
            case 'C' -> code(feed, 31, "YN") == 'Y';
            case 'E', 'P', 'Q' -> true;
            default -> null;
        };
        String attribution = type == 'F' ? new String(feed.bytes, 36, 4, StandardCharsets.US_ASCII).strip() : null;
        if (attribution != null && !attribution.matches("[A-Z0-9]{0,4}")) throw gap("invalid MPID", frames, time);
        String row = """
                {"file_ordinal":%d,"event_ns_et":%d,"receive_ns_utc":null,"transport_sequence":null,                "tracking_number":%d,"message":"%c","order_ref":%s,"replacement_ref":%s,"match_ref":%s,                "source_price_x10000":%s,"source_shares":%s,"trade_price_x10000":%s,"price_basis":%s,                "printable":%s,"cross_type":%s,"attribution":%s,"wire_side":%s,                "before":%s,"after":%s}
                """.formatted(frames, time, Short.toUnsignedInt(fields.getShort(3)), type, id(ref), id(replacement),
                id(match), sourcePrice, quantity, tradePrice, priceBasis, printable,
                type == 'Q' ? quoted((char) feed.bytes[39]) : "null",
                attribution == null ? "null" : "\"" + attribution + "\"",
                type == 'A' || type == 'F' ? quoted((char) feed.bytes[19]) : "null", json(before), json(after));
        if (captureOpeningCross) openingCross = row.strip();
        if (dest != null) dest.write(row);
    }

    private void sessionEvent(ItchHistory.Feed feed, char type, BufferedWriter dest) throws IOException {
        String details;
        switch (type) {
            case 'S' -> details = "\"system_event\":\"" + code(feed, 11, "OSQMEC") + "\"";
            case 'H' -> {
                var state = code(feed, 19, "HPQT");
                var reason = new String(feed.bytes, 21, 4, StandardCharsets.US_ASCII).strip();
                if (!reason.matches("[A-Z0-9]{0,4}")) throw gap("invalid trading action reason", frames, feed.time());
                details = "\"trading_state\":\"%c\",\"reason\":\"%s\"".formatted(state, reason);
            }
            case 'I' -> details = """
                    "cross_type":"%c","imbalance":{"paired_shares":%d,"shares":%d,"direction":"%c",\
                    "far_price_x10000":%d,"near_price_x10000":%d,"reference_price_x10000":%d,"price_variation":"%c"}\
                    """.formatted(code(feed, 48, "OCHA"), feed.fields.getLong(11), feed.fields.getLong(19),
                    code(feed, 27, "BSNOP"), uint(feed, 36), uint(feed, 40), uint(feed, 44),
                    code(feed, 49, " L123456789ABC"));
            default -> throw new IllegalArgumentException("Unexpected session message " + type);
        }
        String row = """
                {"file_ordinal":%d,"event_ns_et":%d,"receive_ns_utc":null,"transport_sequence":null,\
                "tracking_number":%d,"message":"%c",%s}
                """.formatted(frames, feed.time(), Short.toUnsignedInt(feed.fields.getShort(3)), type, details);
        if (type == 'S') systemEvent = row.strip();
        if (type == 'H') tradingAction = row.strip();
        if (type == 'I' && feed.bytes[48] == 'O') openingImbalance = row.strip();
        if (dest != null) dest.write(row);
    }

    private char code(ItchHistory.Feed feed, int offset, String supported) throws IOException {
        char value = (char) feed.bytes[offset];
        if (supported.indexOf(value) < 0) throw gap("invalid message code " + (int) value, frames, feed.time());
        return value;
    }

    private Resting add(long ref, char side, long price, long remaining, long time) throws IOException {
        if (price <= 0 || remaining <= 0 || !ordersSeen.add(ref)) throw gap("invalid or duplicate add " + ref, frames, time);
        var order = new Resting(side, price, remaining, frames);
        open.put(ref, order);
        return order;
    }

    private static long uint(ItchHistory.Feed feed, int offset) {
        return Integer.toUnsignedLong(feed.fields.getInt(offset));
    }

    private static String id(Long value) {
        return value == null ? "null" : "\"" + Long.toUnsignedString(value) + "\"";
    }

    private static String quoted(char value) { return "\"" + value + "\""; }

    private static String json(Resting order) {
        return order == null ? "null" : "{\"side\":\"%c\",\"price_x10000\":%d,\"remaining_shares\":%d,\"priority\":%d}"
                .formatted(order.side, order.price, order.remaining, order.priority);
    }

    private static IOException gap(String reason, long row, long time) {
        return new IOException("DATA_GAP file_ordinal=" + row + " event_ns_et=" + time + " " + reason);
    }
}
