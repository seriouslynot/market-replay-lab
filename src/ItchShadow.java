import com.fredlin.trading.core.TradingCore;
import com.fredlin.trading.journal.Journal;
import com.fredlin.trading.journal.JournalCodec;
import com.fredlin.trading.ledger.AccountView;

import com.fredlin.trading.engine.CancelStatus;
import com.fredlin.trading.engine.EngineLimits;
import com.fredlin.trading.engine.MatchingEngine;
import com.fredlin.trading.engine.ModifyStatus;
import com.fredlin.trading.engine.NewOrder;
import com.fredlin.trading.engine.OrderStatus;
import com.fredlin.trading.engine.OrderView;
import com.fredlin.trading.engine.PlaceResult;
import com.fredlin.trading.engine.Side;
import com.fredlin.trading.engine.Trade;
import com.fredlin.trading.journal.JournalRecord;

import java.io.BufferedWriter;
import java.io.EOFException;
import java.io.UncheckedIOException;
import java.io.IOException;
import java.nio.channels.Channels;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.LocalTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeSet;
import java.util.function.Consumer;
import java.util.stream.Collectors;

/** Runs observable Nasdaq maker-selection probes against MatchingEngine. */
public final class ItchShadow {
    static final String MAKER = "itch-maker";
    static final String TAKER = "shadow-taker";

    private enum Priority { FEED, REFERENCE }
    private enum Counter {
        BOOK_UPDATES, VISIBLE_E, VISIBLE_C, NON_PRINTABLE_C, NON_DISPLAYED_P, CROSS_Q, OPENING_CROSS,
        CLOSING_CROSS, BROKEN_B, CROSSED_BOOK, NON_TRADING_STATE, ENGINE_LIMIT, UNSUPPORTED_ORDERS,
        COMPARED, PASS, MISMATCH, BOOKS_MATCHED, BOOKS_UNCOMPARABLE, BOOK_MISMATCH, REBUILDS,
        PRIORITY_LEVEL_REPAIRS, PLACE_COMMANDS, CANCEL_COMMANDS, MODIFY_COMMANDS, IOC_COMMANDS,
        TERMINAL_CACHE_EVICTIONS, QUARANTINED_BOOKS, DATA_GAP_BOOKS, ENGINE_FAILURE_BOOKS, QUARANTINED_UPDATES
    }

    private static final class DataGap extends IOException {
        DataGap(String message) { super(message); }
    }

    private record Config(Path archive, String selection, long start, long end, Path output,
                          int symbolCount, String engineRevision, Priority priority) {
        static Config parse(String[] args) {
            if (args.length < 7 || args.length > 8) throw new IllegalArgumentException(
                    "Usage: ItchShadow archive.gz ticker|symbols.csv end-et output-dir symbol-count "
                            + "engine-revision feed|reference [start-et]");
            long start = args.length == 8 ? LocalTime.parse(args[7]).toNanoOfDay() : 0;
            long end = LocalTime.parse(args[2]).toNanoOfDay();
            int count = Integer.parseInt(args[4]);
            if (start >= end || count <= 0) throw new IllegalArgumentException("Invalid window or symbol count");
            return new Config(Path.of(args[0]), args[1], start, end, Path.of(args[3]), count, args[5],
                    Priority.valueOf(args[6].toUpperCase(Locale.ROOT)));
        }
    }

    private static final class Resting {
        final long ref, price, priority;
        final Side side;
        final boolean supported;
        long remaining, engineId, engineTotal;
        String textReference;

        Resting(long ref, long price, long shares, long priority, Side side) {
            this.ref = ref;
            this.price = price;
            this.remaining = shares;
            this.priority = priority;
            this.side = side;
            this.supported = price <= EngineLimits.MAX_PRICE && shares <= EngineLimits.MAX_QUANTITY;
        }

        String reference() {
            if (textReference == null) textReference = Long.toUnsignedString(ref);
            return textReference;
        }
    }

    private static final class SideBook {
        final TreeSet<Resting> all, unsupported;
        final HashSet<Long> dirtyPrices = new HashSet<>();

        SideBook(Side side) {
            var price = Comparator.comparingLong((Resting order) -> order.price);
            if (side == Side.BUY) price = price.reversed();
            var order = price.thenComparing((a, b) -> Long.compareUnsigned(a.priority, b.priority));
            all = new TreeSet<>(order);
            unsupported = new TreeSet<>(order);
        }
    }

    private final class Book {
        final String symbol;
        final Map<Long, Resting> open = new HashMap<>();
        final SideBook bids = new SideBook(Side.BUY);
        final SideBook asks = new SideBook(Side.SELL);
        MatchingEngine engine;
        TradingCore core;
        List<AccountView> carry;
        int epoch;
        char tradingState = '?';
        boolean seen, quarantined, preparing;
        int finished;

        Book(String symbol) { this.symbol = symbol; }

        boolean active() { return engine != null || core != null; }

        void suspend() {
            if (core != null) {
                carry = core.accounts();
                for (var side : Side.values()) {
                    for (var order : core.openOrders(side)) {
                        if (core.cancel(order.orderId(), order.clientId()).status() != CancelStatus.CANCELLED) {
                            throw new IllegalStateException("Could not release suspended epoch order");
                        }
                    }
                }
                core = null;
            }
            engine = null;
        }

        List<OrderView> openOrders(Side side) {
            return core == null ? engine.openOrders(side) : core.openOrders(side);
        }

        java.util.Optional<OrderView> lookup(long id) {
            return core == null ? engine.order(id) : core.order(id);
        }

        PlaceResult admit(NewOrder command) {
            return core == null ? engine.place(command) : core.place(command);
        }

        SideBook side(Side side) { return side == Side.BUY ? bids : asks; }

        boolean crossed() {
            return !bids.all.isEmpty() && !asks.all.isEmpty() && bids.all.first().price >= asks.all.first().price;
        }

        void apply(ItchHistory.Feed feed, char type, boolean inWindow) throws DataGap {
            var fields = feed.fields;
            long ref = fields.getLong(11);
            if (inWindow) {
                increment(Counter.BOOK_UPDATES);
                if (!active() && !crossed()) rebuild();
                if (finishedLimit > 0 && active() && finished >= terminalBudget()) {
                    increment(Counter.TERMINAL_CACHE_EVICTIONS);
                    if (core == null) evictTerminalHistory.accept(engine);
                    else core.clearTerminalOrderHistory();
                    finished = 0;
                }
            }
            switch (type) {
                case 'A', 'F' -> insert(ref, displayedSide(feed.bytes[19]), uint(feed, 32), uint(feed, 20), inWindow);
                case 'D' -> remove(find(ref));
                case 'U' -> {
                    long replacement = fields.getLong(19);
                    if (replacement == ref) throw new DataGap("Replacement reused its previous order reference");
                    var old = find(ref);
                    remove(old);
                    insert(replacement, old.side, uint(feed, 31), uint(feed, 27), inWindow);
                }
                case 'X', 'C', 'E' -> {
                    var order = find(ref);
                    long quantity = uint(feed, 19);
                    if (quantity <= 0 || quantity > order.remaining) {
                        throw new DataGap("Invalid reduction " + quantity + " for " + order.reference()
                                + " with " + order.remaining + " remaining");
                    }
                    boolean evaluated = type == 'E' && inWindow && evaluate(order, quantity, fields.getLong(23));
                    reduce(order, quantity, evaluated);
                }
                default -> throw new IllegalArgumentException("Not a displayed book update: " + type);
            }
        }

        int terminalBudget() {
            if (!adaptiveCache) return finishedLimit;
            return (int) Math.min(EngineLimits.FINISHED_ORDERS_TO_KEEP,
                    finishedLimit + (long) Math.min(open.size(), 14_000));
        }

        Resting find(long ref) throws DataGap {
            var order = open.get(ref);
            if (order == null) throw new DataGap("Missing displayed order " + Long.toUnsignedString(ref));
            return order;
        }

        void insert(long ref, Side direction, long price, long quantity, boolean inWindow) throws DataGap {
            if (price <= 0 || quantity <= 0 || open.containsKey(ref)) {
                throw new DataGap("Invalid or duplicate displayed order " + Long.toUnsignedString(ref));
            }
            var order = new Resting(ref, price, quantity, config.priority == Priority.REFERENCE ? ref : frames, direction);
            open.put(ref, order);
            if (preparing) {
                if (trace != null) seedSources.put(ref, new Source(frames, time, message));
                return;
            }
            var levels = side(direction);
            levels.all.add(order);
            if (!order.supported) {
                levels.unsupported.add(order);
                if (inWindow) increment(Counter.UNSUPPORTED_ORDERS);
            }
            if (!active()) return;
            if (crossed()) {
                if (trace != null) throw new DataGap("Ledger replay window entered a crossed book");
                suspend();
                return;
            }
            if (!order.supported) return;
            var later = levels.all.higher(order);
            if (later != null && later.price == order.price) levels.dirtyPrices.add(order.price);
            place(order);
        }

        void forget(Resting order) {
            open.remove(order.ref);
            if (preparing) {
                if (trace != null) seedSources.remove(order.ref);
                return;
            }
            var levels = side(order.side);
            levels.all.remove(order);
            if (!order.supported) levels.unsupported.remove(order);
        }

        void remove(Resting order) {
            if (active() && order.supported) cancel(order);
            forget(order);
        }

        void cancel(Resting order) {
            increment(Counter.CANCEL_COMMANDS);
            finished++;
            var result = core == null ? engine.cancel(order.engineId, MAKER) : core.cancel(order.engineId, MAKER);
            if (trace != null) record(order.ref, new JournalRecord.Cancel(traceSequence(), order.engineId, MAKER, result.status()));
            if (result.status() != CancelStatus.CANCELLED) {
                throw new IllegalStateException("Engine could not cancel " + order.reference());
            }
        }

        void reduce(Resting order, long quantity, boolean evaluated) {
            if (!evaluated && active() && order.supported) {
                if (quantity == order.remaining) {
                    remove(order);
                    return;
                }
                order.engineTotal -= quantity;
                increment(Counter.MODIFY_COMMANDS);
                var result = core == null ? engine.modify(order.engineId, MAKER, order.price, order.engineTotal)
                        : core.modify(order.engineId, MAKER, order.price, order.engineTotal);
                if (trace != null) record(order.ref, new JournalRecord.Modify(traceSequence(), order.engineId,
                        MAKER, order.price, order.engineTotal, result.status(), result.trades()));
                if (result.status() != ModifyStatus.MODIFIED || !result.trades().isEmpty()
                        || result.order().remainingQuantity() != order.remaining - quantity) {
                    throw new IllegalStateException("Engine could not reduce " + order.reference());
                }
            }
            order.remaining -= quantity;
            if (order.remaining == 0) forget(order);
        }

        void place(Resting order) {
            increment(Counter.PLACE_COMMANDS);
            var command = new NewOrder(MAKER, symbol, order.side, order.price, order.remaining, order.reference());
            var result = admit(command);
            if (trace != null) recordPlace(order.ref, command, result);
            if (result.order().status() != OrderStatus.NEW || !result.trades().isEmpty()
                    || result.order().remainingQuantity() != order.remaining) {
                throw new IllegalStateException("Engine could not insert " + order.reference());
            }
            order.engineId = result.order().orderId();
            order.engineTotal = order.remaining;
        }

        void rebuild() {
            if (active() || !open.isEmpty()) increment(Counter.REBUILDS);
            if (durableShard == null) {
                engine = new MatchingEngine(symbol);
            } else {
                suspend();
                core = new TradingCore(symbol, durableShard.writer(symbol, ++epoch), durableShard::countPosting);
                if (carry == null) {
                    core.deposit(MAKER, 100_000_000_000_000_000L, 1_000_000_000_000L);
                    core.deposit(TAKER, 100_000_000_000_000_000L, 1_000_000_000_000L);
                } else {
                    for (var balance : carry) core.deposit(balance.accountId(), balance.cashTotal(), balance.positionTotal());
                    carry = null;
                }
            }
            finished = 0;
            for (var side : List.of(bids, asks)) {
                side.dirtyPrices.clear();
                for (var order : side.all) if (order.supported) place(order);
            }
        }

        void repairPriority(Side direction) {
            var side = side(direction);
            for (long price : side.dirtyPrices) repairLevel(side, direction, price);
            side.dirtyPrices.clear();
        }

        void repairSweepPriority(Side direction, long quantity) {
            var side = side(direction);
            if (side.dirtyPrices.isEmpty()) return;
            for (var order : side.all) {
                if (!order.supported) continue;
                if (side.dirtyPrices.remove(order.price)) repairLevel(side, direction, order.price);
                quantity -= order.remaining;
                if (quantity <= 0) return;
            }
        }

        void repairLevel(SideBook side, Side direction, long price) {
            var beginning = new Resting(0, price, 1, 0, direction);
            var level = side.all.tailSet(beginning, true).stream().takeWhile(order -> order.price == price)
                    .filter(order -> order.supported).toList();
            // Intervening removals may already have restored priority.
            long previous = 0;
            for (int index = 0; index < level.size(); index++) {
                var order = level.get(index);
                if (order.engineId < previous) {
                    var suffix = level.subList(adaptiveCache ? index : 0, level.size());
                    suffix.forEach(this::cancel);
                    suffix.forEach(this::place);
                    increment(Counter.PRIORITY_LEVEL_REPAIRS);
                    return;
                }
                previous = order.engineId;
            }
        }

        boolean evaluate(Resting expected, long quantity, long match) {
            if (!active()) {
                increment(Counter.CROSSED_BOOK);
                return false;
            }
            if (tradingState != '?' && tradingState != 'T') {
                increment(Counter.NON_TRADING_STATE);
                return false;
            }
            var levels = side(expected.side);
            if (!expected.supported || (!levels.unsupported.isEmpty()
                    && levels.all.comparator().compare(levels.unsupported.first(), expected) < 0)) {
                increment(Counter.ENGINE_LIMIT);
                return false;
            }

            if (finishedLimit == 0) repairPriority(expected.side);
            else repairSweepPriority(expected.side, quantity);
            var takerSide = expected.side.opposite();
            // Deliberately hold out the observed maker price from the inferred IOC.
            long limit = takerSide == Side.BUY ? EngineLimits.MAX_PRICE : 1;
            increment(Counter.IOC_COMMANDS);
            var command = NewOrder.ioc(TAKER, symbol, takerSide, limit, quantity);
            var result = admit(command);
            if (trace != null) recordPlace(expected.ref, command, result);
            increment(Counter.COMPARED);
            finished++;
            var trades = result.trades();
            long remaining = lookup(expected.engineId).map(order -> order.remainingQuantity()).orElse(-1L);
            if (trades.size() == 1 && makerId(trades.getFirst()) == expected.engineId
                    && trades.getFirst().price() == expected.price && trades.getFirst().quantity() == quantity
                    && trades.getFirst().takerSide() == takerSide && remaining == expected.remaining - quantity) {
                increment(Counter.PASS);
                if (remaining == 0) finished++;
            } else {
                increment(Counter.MISMATCH);
                if (firstDifference == null) {
                    firstDifference = location("E", symbol);
                    firstDifference.put("match_ref", Long.toUnsignedString(match));
                    firstDifference.put("taker", Map.of("side", takerSide, "limit_x10000", limit, "shares", quantity));
                    firstDifference.put("expected", Map.of("maker_ref", expected.reference(), "price_x10000", expected.price,
                            "shares", quantity, "maker_remaining_before", expected.remaining,
                            "maker_remaining_after", expected.remaining - quantity));
                    firstDifference.put("actual_trade_count", trades.size());
                    firstDifference.put("actual_first_trades", trades.stream().limit(8).map(this::describe).toList());
                    firstDifference.put("actual_expected_maker_remaining", remaining);
                }
                // Seed the next probe from wire state after recording this difference.
                suspend();
            }
            return true;
        }

        Map<String, Object> describe(Trade trade) {
            var ref = lookup(makerId(trade)).map(order -> order.clientOrderId()).orElse("UNAVAILABLE");
            return Map.of("maker_ref", ref, "price_x10000", trade.price(), "shares", trade.quantity(),
                    "taker_side", trade.takerSide());
        }

        void compareBook() {
            if (crossed()) {
                increment(Counter.BOOKS_UNCOMPARABLE);
                return;
            }
            if (!active()) rebuild();
            for (Side side : Side.values()) {
                repairPriority(side);
                var expected = side(side).all.stream().filter(order -> order.supported).toList();
                var actual = openOrders(side);
                if (expected.size() != actual.size()) {
                    bookDifference(side, "order_count", expected.size(), actual.size());
                    return;
                }
                for (int index = 0; index < expected.size(); index++) {
                    var left = expected.get(index);
                    var right = actual.get(index);
                    if (!left.reference().equals(right.clientOrderId()) || left.price != right.price()
                            || left.remaining != right.remainingQuantity()) {
                        bookDifference(side, "order_at_" + index,
                                Map.of("ref", left.reference(), "price_x10000", left.price, "shares", left.remaining),
                                Map.of("ref", right.clientOrderId(), "price_x10000", right.price(),
                                        "shares", right.remainingQuantity()));
                        return;
                    }
                }
            }
            if (core != null) {
                long cash = 0;
                long shares = 0;
                for (var bid : core.openOrders(Side.BUY)) cash = Math.addExact(cash,
                        Math.multiplyExact(bid.price(), bid.remainingQuantity()));
                for (var ask : core.openOrders(Side.SELL)) shares = Math.addExact(shares, ask.remainingQuantity());
                var maker = core.account(MAKER).orElseThrow();
                var taker = core.account(TAKER).orElseThrow();
                if (maker.cashFrozen() != cash || maker.positionFrozen() != shares
                        || taker.cashFrozen() != 0 || taker.positionFrozen() != 0) {
                    bookDifference(Side.BUY, "ledger_reservations", List.of(cash, shares),
                            List.of(maker.cashFrozen(), maker.positionFrozen(), taker.cashFrozen(), taker.positionFrozen()));
                    return;
                }
            }
            increment(Counter.BOOKS_MATCHED);
        }

        void bookDifference(Side side, String field, Object expected, Object actual) {
            increment(Counter.BOOK_MISMATCH);
            if (firstDifference != null) return;
            firstDifference = location("ENDING_BOOK", symbol);
            firstDifference.put("side", side);
            firstDifference.put("field", field);
            firstDifference.put("expected", expected);
            firstDifference.put("actual", actual);
        }
    }

    private final Config config;
    private DurableShard durableShard;
    private final int finishedLimit;
    private final boolean adaptiveCache;
    private final Consumer<MatchingEngine> evictTerminalHistory;
    private final Book[] byLocate = new Book[65_536];
    private final Map<String, Book> selected = new LinkedHashMap<>();
    private record MatchRecord(long match, long order, char type) {}

    /** One ordered file per worker, with a symbol and epoch envelope around each core record. */
    private static final class DurableShard implements AutoCloseable {
        final FileChannel file;
        final BufferedWriter writer;
        final int capacity;
        final StringBuilder pending = new StringBuilder(1024 * 1024);
        int count;
        long ordinal, records, forces, forceNs, postings;

        DurableShard(Path path, int capacity) throws IOException {
            this.capacity = capacity;
            file = FileChannel.open(path, StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE);
            writer = new BufferedWriter(Channels.newWriter(file, StandardCharsets.UTF_8), 1024 * 1024);
        }

        Journal writer(String symbol, int epoch) {
            String prefix = symbol + "\t" + epoch + "\t";
            return new Journal() {
                @Override public void append(JournalRecord record) {
                    pending.append(prefix).append(ordinal).append('\t').append(JournalCodec.encode(record)).append('\n');
                    records++;
                    if (++count == capacity) {
                        try { commit(); }
                        catch (IOException error) { throw new UncheckedIOException(error); }
                    }
                }

                @Override public List<JournalRecord> readAll() {
                    throw new UnsupportedOperationException("Extract one symbol epoch to recover its core journal");
                }
            };
        }

        void countPosting(com.fredlin.trading.ledger.Posting posting) { postings++; }

        void commit() throws IOException {
            if (count == 0) return;
            writer.write(pending.toString());
            writer.flush();
            long start = System.nanoTime();
            file.force(false);
            forceNs += System.nanoTime() - start;
            forces++;
            pending.setLength(0);
            count = 0;
        }

        @Override public void close() throws IOException { writer.close(); }
    }

    /** Keeps exact execution keys without retaining one Java object per source record. */
    private static final class MatchSet {
        private long[] matches = new long[1024];
        private long[] orders = new long[1024];
        private byte[] types = new byte[1024];
        private int size;

        boolean add(long match, long order, char type) {
            if (size + 1 > types.length * 7L / 10) grow();
            int index = index(match, order, type);
            while (types[index] != 0) {
                if (types[index] == type && matches[index] == match && orders[index] == order) return false;
                index = (index + 1) & (types.length - 1);
            }
            matches[index] = match;
            orders[index] = order;
            types[index] = (byte) type;
            size++;
            return true;
        }

        private int index(long match, long order, char type) {
            long hash = (match ^ Long.rotateLeft(order, 27) ^ type) * 0x9E3779B97F4A7C15L;
            hash ^= hash >>> 32;
            hash *= 0xD6E8FEB86659FD93L;
            return (int) (hash ^ (hash >>> 32)) & (types.length - 1);
        }

        private void grow() {
            var previousMatches = matches;
            var previousOrders = orders;
            var previousTypes = types;
            int capacity = Math.multiplyExact(types.length, 2);
            matches = new long[capacity];
            orders = new long[capacity];
            types = new byte[capacity];
            size = 0;
            for (int index = 0; index < previousTypes.length; index++) {
                if (previousTypes[index] != 0) add(previousMatches[index], previousOrders[index],
                        (char) previousTypes[index]);
            }
        }
    }

    private final HashSet<MatchRecord> matches = new HashSet<>();
    private final MatchSet dayMatches;
    private final long[] counts = new long[Counter.values().length];
    private long frames, time = -1;
    private String message = "", symbol = "";
    private Map<String, Object> firstDifference, failure;
    private List<TraceCommand> trace;
    private Map<Long, Source> seedSources;
    private String tracePhase;
    private int stockLocate, traceSeedCount, excludedSeedOrders;
    private long traceFirstSeq;

    private record Source(long ordinal, long time, String message) {}
    record TraceCommand(String phase, long ordinal, long time, String message, String reference, JournalRecord expected) {}
    record TraceResult(int locate, int seedCommands, int excludedSeedOrders, long frames, Map<String, Long> counts,
                       List<TraceCommand> commands, List<OrderView> bids, List<OrderView> asks) {}

    static TraceResult traceFundedWindow(Path archive, String ticker, long start, long end, long firstSequence)
            throws IOException {
        var shadow = new ItchShadow(new Config(archive, ticker, start, end, null, 1, "", Priority.REFERENCE));
        shadow.trace = new ArrayList<>();
        shadow.seedSources = new HashMap<>();
        shadow.traceFirstSeq = firstSequence;
        shadow.tracePhase = "SEED";
        var book = shadow.selected.get(ticker);
        book.preparing = true;
        try {
            shadow.scan();
            if (book.engine == null || book.crossed()) throw new DataGap("No uncrossed funded window to validate");
            shadow.tracePhase = "ENDING_BOOK";
            book.compareBook();
            if (shadow.firstDifference != null) throw new IllegalStateException(json(shadow.firstDifference));
            if (shadow.count(Counter.COMPARED) == 0 || shadow.count(Counter.COMPARED) != shadow.count(Counter.VISIBLE_E)) {
                throw new DataGap("Window requires at least one E execution and coverage of every E execution");
            }
        } catch (IOException | IllegalStateException error) {
            throw new IOException("ITCH frame " + shadow.frames + " (" + shadow.message + ") at source ns "
                    + shadow.time + ": " + error.getMessage(), error);
        }
        return new TraceResult(shadow.stockLocate, shadow.traceSeedCount, shadow.excludedSeedOrders,
                shadow.frames, shadow.namedCounts(),
                List.copyOf(shadow.trace), book.engine.openOrders(Side.BUY), book.engine.openOrders(Side.SELL));
    }

    private long traceSequence() { return traceFirstSeq + trace.size(); }

    private void record(long ref, JournalRecord expected) {
        var source = tracePhase.equals("SEED") ? seedSources.get(ref) : new Source(frames, time, message);
        trace.add(new TraceCommand(tracePhase, source.ordinal, source.time, source.message, Long.toUnsignedString(ref), expected));
    }

    private void recordPlace(long ref, NewOrder command, PlaceResult result) {
        record(ref, new JournalRecord.Place(traceSequence(), command, result.order().orderId(),
                result.order().status(), result.reason(), result.trades()));
    }

    private void startTraceWindow(Book book) throws DataGap {
        if (!book.seen || book.tradingState != 'T') throw new DataGap("Opening book is outside continuous trading");
        prepareDayWindow();
        if (book.crossed()) throw new DataGap("Opening book is crossed");
        excludedSeedOrders = book.bids.unsupported.size() + book.asks.unsupported.size();
        if (book.engine == null) book.rebuild();
        seedSources.clear();
        traceSeedCount = trace.size();
        tracePhase = "WINDOW";
    }

    private ItchShadow(Config config) throws IOException {
        this.config = config;
        this.finishedLimit = 0;
        this.adaptiveCache = false;
        this.evictTerminalHistory = null;
        this.dayMatches = null;
        if (config.selection.matches("[A-Z0-9.]{1,8}")) {
            if (config.symbolCount != 1) throw new IllegalArgumentException("A ticker requires symbol-count=1");
            selected.put(config.selection, new Book(config.selection));
        } else {
            try (var cohort = Files.lines(Path.of(config.selection))) {
                var lines = cohort.iterator();
                if (!lines.hasNext() || !lines.next().startsWith("symbol,stock_locate,")) {
                    throw new IllegalArgumentException("Expected an ItchHistory symbols.csv");
                }
                while (lines.hasNext() && selected.size() < config.symbolCount) {
                    var row = lines.next().split(",", 3);
                    if (row.length < 2 || selected.containsKey(row[0])) {
                        throw new IllegalArgumentException("Invalid or duplicate symbol row");
                    }
                    int locate = Integer.parseInt(row[1]);
                    if (locate < 0 || locate >= byLocate.length || byLocate[locate] != null) {
                        throw new IllegalArgumentException("Invalid or duplicate stock locate " + locate);
                    }
                    var book = new Book(row[0]);
                    byLocate[locate] = book;
                    selected.put(row[0], book);
                }
            }
            if (selected.size() != config.symbolCount) throw new IllegalArgumentException("Not enough cohort symbols");
        }
    }

    ItchShadow(int finishedLimit, boolean adaptiveCache, Consumer<MatchingEngine> evictTerminalHistory) {
        this.config = new Config(null, "", 0, Long.MAX_VALUE, null, 0, "", Priority.REFERENCE);
        this.finishedLimit = finishedLimit;
        this.adaptiveCache = adaptiveCache;
        this.evictTerminalHistory = evictTerminalHistory;
        this.dayMatches = new MatchSet();
    }

    void attachJournal(Path path, int batch) throws IOException {
        durableShard = new DurableShard(path, batch);
    }

    void closeJournal() throws IOException {
        if (durableShard != null) durableShard.close();
    }

    void commitJournal() throws IOException {
        if (durableShard != null) durableShard.commit();
    }

    Map<String, Long> journalMetrics() {
        return durableShard == null ? Map.of() : Map.of("records", durableShard.records,
                "forces", durableShard.forces, "force_ns", durableShard.forceNs, "postings", durableShard.postings);
    }

    void acceptDayFrame(ItchHistory.Feed feed, long ordinal, boolean inWindow) throws IOException {
        if (durableShard != null) durableShard.ordinal = ordinal;
        int locate = feed.locate();
        var book = byLocate[locate];
        char type = (char) feed.bytes[0];
        frames = ordinal;
        time = feed.time();
        if (type == 'R') {
            String ticker = feed.symbol();
            if (book != null || selected.containsKey(ticker)) throw new DataGap("Duplicate stock directory at " + ordinal);
            book = new Book(ticker);
            book.preparing = !inWindow;
            selected.put(ticker, book);
            byLocate[locate] = book;
            return;
        }
        if (book == null) throw new DataGap("Missing stock directory for locate " + locate + " at " + ordinal);
        if (book.quarantined) {
            if (ItchHistory.isBookUpdate(type)) increment(Counter.QUARANTINED_UPDATES);
            return;
        }
        try {
            if (type == 'H') book.tradingState = (char) feed.bytes[19];
            else {
                if (inWindow) accountTrade(feed, type);
                if (ItchHistory.isBookUpdate(type)) book.apply(feed, type, inWindow);
            }
        } catch (DataGap | IllegalStateException error) {
            book.quarantined = true;
            book.suspend();
            increment(Counter.QUARANTINED_BOOKS);
            increment(error instanceof DataGap ? Counter.DATA_GAP_BOOKS : Counter.ENGINE_FAILURE_BOOKS);
            if (failure == null) {
                message = String.valueOf(type);
                symbol = book.symbol;
                recordFailure(error instanceof DataGap ? "DATA_GAP" : "MISMATCH", error.getMessage());
            }
        }
    }

    long prepareDayWindow() {
        long live = 0;
        for (var book : selected.values()) {
            if (book.quarantined) continue;
            book.preparing = false;
            for (var order : book.open.values()) {
                var side = book.side(order.side);
                side.all.add(order);
                if (!order.supported) side.unsupported.add(order);
            }
            live += book.open.size();
            if (!book.open.isEmpty() && !book.crossed()) book.rebuild();
        }
        // Pre-window order placement is outside the measured command counts.
        counts[Counter.PLACE_COMMANDS.ordinal()] = 0;
        counts[Counter.REBUILDS.ordinal()] = 0;
        return live;
    }

    void finishDayBooks() {
        for (var book : selected.values()) if (!book.quarantined) book.compareBook();
    }

    Map<String, Long> namedCounts() {
        var totals = new LinkedHashMap<String, Long>();
        for (var counter : Counter.values()) totals.put(counter.name().toLowerCase(Locale.ROOT), count(counter));
        return totals;
    }

    int symbolCount() { return selected.size(); }
    Map<String, Object> firstDifference() { return firstDifference; }
    Map<String, Object> firstFailure() { return failure; }

    public static void main(String[] args) throws IOException {
        int exit = new ItchShadow(Config.parse(args)).run();
        if (exit != 0) System.exit(exit);
    }

    private int run() throws IOException {
        Files.createDirectory(config.output);
        long start = System.nanoTime();
        try {
            scan();
            for (var book : selected.values()) {
                if (!book.seen) throw new DataGap("Missing stock directory for " + book.symbol);
                book.compareBook();
            }
        } catch (EOFException error) {
            recordFailure("DATA_GAP", "Archive ended before the exclusive boundary or within a frame");
        } catch (IOException error) {
            recordFailure("DATA_GAP", error.getMessage());
        } catch (IllegalStateException error) {
            recordFailure("MISMATCH", error.getMessage());
        }
        String status = failure != null ? (String) failure.get("status")
                : firstDifference != null ? "MISMATCH"
                : count(Counter.COMPARED) == 0 ? "INSUFFICIENT_OBSERVABILITY" : "PASS";
        var report = new LinkedHashMap<String, Object>();
        report.put("status", status);
        report.put("path", "ITCH_5_0_TO_MATCHING_ENGINE_WITH_INFERRED_IOC");
        report.put("archive", config.archive.toAbsolutePath().toString());
        report.put("archive_bytes", Files.isRegularFile(config.archive) ? Files.size(config.archive) : null);
        report.put("selection", config.selection);
        report.put("symbols", selected.size());
        report.put("start_et_inclusive", LocalTime.ofNanoOfDay(config.start).toString());
        report.put("end_et_exclusive", LocalTime.ofNanoOfDay(config.end).toString());
        report.put("timezone", "America/New_York");
        report.put("engine_revision", config.engineRevision);
        report.put("priority", config.priority);
        report.put("frames_scanned", frames);
        report.put("wall_ms_scan_and_matching", (System.nanoTime() - start) / 1_000_000);
        var totals = new LinkedHashMap<String, Long>();
        for (var counter : Counter.values()) totals.put(counter.name().toLowerCase(Locale.ROOT), count(counter));
        report.put("counts", totals);
        report.put("displayed_execution_coverage", Map.of("compared", count(Counter.COMPARED),
                "total", count(Counter.VISIBLE_E) + count(Counter.VISIBLE_C)));
        report.put("first_difference", firstDifference);
        report.put("failure", failure);
        Path path = config.output.resolve("report.json");
        Files.writeString(path, json(report) + "\n");
        System.out.println(status + " " + path);
        return switch (status) {
            case "PASS" -> 0;
            case "MISMATCH" -> 1;
            default -> 2;
        };
    }

    private void scan() throws IOException {
        try (var feed = new ItchHistory.Feed(config.archive)) {
            while (true) {
                char type = feed.next();
                frames++;
                message = String.valueOf(type);
                int locate = feed.locate();
                var book = byLocate[locate];
                symbol = book == null ? "" : book.symbol;
                if (feed.time() < time) throw new DataGap("Source timestamp moved backwards");
                time = feed.time();
                if (time >= config.end) return;
                boolean inWindow = time >= config.start;
                if (trace != null && inWindow && tracePhase.equals("SEED")) {
                    startTraceWindow(selected.get(config.selection));
                }
                if (type == 'R') {
                    var directory = selected.get(feed.symbol());
                    if ((book != null && book != directory)
                            || (directory != null && directory.seen && book != directory)) {
                        throw new DataGap("Stock directory disagrees with the selected symbol or locate");
                    }
                    if (directory != null) {
                        if (book == null && !config.selection.equals(directory.symbol)) {
                            throw new DataGap("Cohort locate disagrees for " + directory.symbol);
                        }
                        directory.seen = true;
                        if (trace != null) stockLocate = locate;
                        byLocate[locate] = directory;
                    }
                    continue;
                }
                if (book == null) continue;
                if (!book.seen) throw new DataGap("Selected stock event preceded its directory");
                if (type == 'H') {
                    book.tradingState = (char) feed.bytes[19];
                    if (trace != null && inWindow && book.tradingState != 'T') {
                        throw new DataGap("Funded comparison requires uninterrupted continuous trading");
                    }
                } else {
                    if (trace != null && inWindow && (type == 'B' || type == 'Q' || type == 'C')) {
                        throw new DataGap("Funded comparison excludes auctions, trade breaks and price-override executions");
                    }
                    if (inWindow) accountTrade(feed, type);
                    if (ItchHistory.isBookUpdate(type)) book.apply(feed, type, inWindow);
                }
            }
        }
    }

    private void accountTrade(ItchHistory.Feed feed, char type) throws DataGap {
        int offset = switch (type) {
            case 'E', 'C' -> 23;
            case 'P' -> 36;
            case 'Q' -> 31;
            default -> 0;
        };
        // One execution can generate separate visible updates, with a shared match reference.
        if (offset != 0) {
            long order = type == 'C' || type == 'E' ? feed.fields.getLong(11) : 0;
            long match = feed.fields.getLong(offset);
            boolean added = dayMatches == null ? matches.add(new MatchRecord(match, order, type))
                    : dayMatches.add(match, order, type);
            if (!added) {
                throw new DataGap("Duplicate execution record");
            }
        }
        switch (type) {
            case 'E' -> increment(Counter.VISIBLE_E);
            case 'C' -> {
                increment(Counter.VISIBLE_C);
                if (feed.bytes[31] == 'N') increment(Counter.NON_PRINTABLE_C);
            }
            case 'P' -> increment(Counter.NON_DISPLAYED_P);
            case 'Q' -> {
                increment(Counter.CROSS_Q);
                if (feed.bytes[39] == 'O') increment(Counter.OPENING_CROSS);
                if (feed.bytes[39] == 'C') increment(Counter.CLOSING_CROSS);
            }
            case 'B' -> increment(Counter.BROKEN_B);
            default -> { }
        }
    }

    private void recordFailure(String status, String reason) {
        failure = location(message, symbol);
        failure.put("status", status);
        failure.put("reason", reason);
    }

    private Map<String, Object> location(String message, String symbol) {
        var result = new LinkedHashMap<String, Object>();
        result.put("file_ordinal", frames);
        result.put("time_ns_et", time);
        result.put("message", message);
        result.put("symbol", symbol);
        return result;
    }

    private void increment(Counter count) { counts[count.ordinal()]++; }
    private long count(Counter count) { return counts[count.ordinal()]; }

    private static Side displayedSide(byte side) throws DataGap {
        return switch (side) {
            case 'B' -> Side.BUY;
            case 'S' -> Side.SELL;
            default -> throw new DataGap("Invalid displayed order side");
        };
    }

    private static long makerId(Trade trade) {
        return trade.takerSide() == Side.BUY ? trade.sellOrderId() : trade.buyOrderId();
    }

    private static long uint(ItchHistory.Feed feed, int offset) {
        return Integer.toUnsignedLong(feed.fields.getInt(offset));
    }

    static String json(Object value) {
        return switch (value) {
            case null -> "null";
            case Number number -> number.toString();
            case Map<?, ?> map -> map.entrySet().stream().map(e -> json(e.getKey()) + ":" + json(e.getValue()))
                    .collect(Collectors.joining(",", "{", "}"));
            case List<?> list -> list.stream().map(ItchShadow::json).collect(Collectors.joining(",", "[", "]"));
            default -> {
                var result = new StringBuilder("\"");
                for (char c : value.toString().toCharArray()) {
                    if (c == '"' || c == '\\') result.append('\\').append(c);
                    else if (c < 32) result.append(String.format("\\u%04x", (int) c));
                    else result.append(c);
                }
                yield result.append('"').toString();
            }
        };
    }
}
