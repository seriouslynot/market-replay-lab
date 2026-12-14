import com.fredlin.trading.core.TradingCore;
import com.fredlin.trading.engine.NewOrder;
import com.fredlin.trading.engine.OrderStatus;
import com.fredlin.trading.engine.OrderView;
import com.fredlin.trading.engine.Side;
import com.fredlin.trading.engine.Trade;
import com.fredlin.trading.journal.FileJournal;
import com.fredlin.trading.journal.FileJournal.FsyncPolicy;
import com.fredlin.trading.journal.Journal;
import com.fredlin.trading.journal.JournalCodec;
import com.fredlin.trading.journal.JournalRecord;
import com.fredlin.trading.ledger.AccountView;
import com.fredlin.trading.ledger.Asset;
import com.fredlin.trading.ledger.Posting;

import java.io.IOException;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.DigestInputStream;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.LocalDate;
import java.time.LocalTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Properties;

/** Executes one fixed ITCH-derived command plan through TradingCore and FileJournal. */
public final class ItchLedgerReplay {
    private static final int FUNDING_RECORDS = 2;
    private static final String JOURNAL = "trading.journal";

    public static void main(String[] args) throws IOException {
        if (args.length == 0) throw new IllegalArgumentException("Select plan, run or risk");
        switch (args[0]) {
            case "plan" -> {
                if (args.length != 8) throw new IllegalArgumentException(
                        "plan archive.gz symbol trading-date start-et end-et output-dir engine-revision");
                plan(Path.of(args[1]), args[2], LocalDate.parse(args[3]), LocalTime.parse(args[4]),
                        LocalTime.parse(args[5]), Path.of(args[6]), args[7]);
            }
            case "run" -> {
                if (args.length < 6 || args.length > 7) throw new IllegalArgumentException(
                        "run plan-dir run-dir GROUP|EVERY_RECORD batch-size seed|all [before:seq|after:seq]");
                var policy = FsyncPolicy.valueOf(args[3]);
                int batch = Integer.parseInt(args[4]);
                boolean seed = switch (args[5]) {
                    case "seed" -> true;
                    case "all" -> false;
                    default -> throw new IllegalArgumentException("Select seed or all");
                };
                if (batch < 1 || (policy == FsyncPolicy.EVERY_RECORD && batch != 1)
                        || policy == FsyncPolicy.OS_DEFAULT) throw new IllegalArgumentException("Invalid durable batch policy");
                var fault = args.length == 7 ? Fault.parse(args[6], policy) : null;
                run(load(Path.of(args[1])), Path.of(args[2]), policy, batch, seed, fault);
            }
            case "risk" -> {
                if (args.length != 3) throw new IllegalArgumentException("risk plan-dir run-dir");
                risk(load(Path.of(args[1])), Path.of(args[2]));
            }
            default -> throw new IllegalArgumentException("Select plan, run or risk");
        }
    }

    private static void plan(Path archive, String symbol, LocalDate date, LocalTime start, LocalTime end,
                             Path output, String engineRevision) throws IOException {
        if (!symbol.matches("[A-Z0-9.]{1,8}") || !start.isBefore(end)) {
            throw new IllegalArgumentException("Expected one ticker and an increasing session window");
        }
        Files.createDirectory(output);
        ItchShadow.TraceResult trace;
        try {
            trace = ItchShadow.traceFundedWindow(archive, symbol, start.toNanoOfDay(), end.toNanoOfDay(),
                    FUNDING_RECORDS + 1);
        } catch (IOException error) {
            writeJson(output.resolve("failure.json"), Map.of("status", "SOURCE_PLAN_FAILED", "reason", error.getMessage()));
            throw error;
        }
        var funding = funding(trace.commands());
        var commands = output.resolve("command-plan.journal");
        var references = output.resolve("source-commands.csv");
        try (var rows = Files.newBufferedWriter(commands); var refs = Files.newBufferedWriter(references)) {
            refs.write("journal_sequence,phase,stock_locate,file_ordinal,time_ns_et,source_message,order_reference\n");
            for (var deposit : funding) {
                rows.write(JournalCodec.encode(deposit) + "\n");
                refs.write(deposit.seq() + ",FUNDING,,,,,\n");
            }
            for (var entry : trace.commands()) {
                rows.write(JournalCodec.encode(entry.expected()) + "\n");
                refs.write(entry.expected().seq() + "," + entry.phase() + "," + trace.locate() + "," + entry.ordinal()
                        + "," + entry.time() + "," + entry.message() + "," + entry.reference() + "\n");
            }
        }
        int seed = FUNDING_RECORDS + trace.seedCommands();
        String planHash = hash(commands);
        String sourceHash = hash(references);
        String endingBook = bookDigest(trace.bids(), trace.asks());
        Files.writeString(output.resolve("plan.properties"), "symbol=" + symbol + "\nseed_records=" + seed
                + "\nplan_sha256=" + planHash + "\nsource_commands_sha256=" + sourceHash
                + "\nending_book_sha256=" + endingBook + "\n");
        writeJson(output.resolve("manifest.json"), Map.ofEntries(
                Map.entry("status", "PASS"), Map.entry("source", "Nasdaq TotalView-ITCH 5.0"),
                Map.entry("archive", archive.getFileName().toString()), Map.entry("archive_bytes", Files.size(archive)),
                Map.entry("archive_sha256", hash(archive)), Map.entry("declared_trade_date", date.toString()),
                Map.entry("timezone", "America/New_York"), Map.entry("symbol", symbol), Map.entry("stock_locate", trace.locate()),
                Map.entry("start_et_inclusive", start), Map.entry("end_et_exclusive", end),
                Map.entry("frames_scanned", trace.frames()), Map.entry("source_counts", trace.counts()),
                Map.entry("engine_revision", engineRevision), Map.entry("account_model", "SYNTHETIC_FUNDED_MAKER_AND_TAKER"),
                Map.entry("funding_policy", "sum of all buy reservations and sell quantities per role"),
                Map.entry("funding", funding.stream().map(ItchLedgerReplay::depositFields).toList()),
                Map.entry("seed_records", seed), Map.entry("excluded_seed_orders", trace.excludedSeedOrders()),
                Map.entry("command_records", FUNDING_RECORDS + trace.commands().size()),
                Map.entry("cash_unit", "USD x 10000"), Map.entry("quantity_unit", "shares"),
                Map.entry("plan_sha256", planHash), Map.entry("source_commands_sha256", sourceHash),
                Map.entry("ending_book_sha256", endingBook)));
    }

    private static List<JournalRecord.Deposit> funding(List<ItchShadow.TraceCommand> commands) {
        long[] maker = new long[2], taker = new long[2];
        for (var entry : commands) {
            if (entry.expected() instanceof JournalRecord.Place place) {
                var order = place.command();
                var balance = order.clientId().equals(ItchShadow.MAKER) ? maker : taker;
                if (order.side() == Side.BUY) {
                    balance[0] = Math.addExact(balance[0], Math.multiplyExact(order.price(), order.quantity()));
                } else {
                    balance[1] = Math.addExact(balance[1], order.quantity());
                }
            }
        }
        return List.of(new JournalRecord.Deposit(1, ItchShadow.MAKER, maker[0], maker[1]),
                new JournalRecord.Deposit(2, ItchShadow.TAKER, taker[0], taker[1]));
    }

    private record Plan(String symbol, int seed, String hash, String endingBook, List<JournalRecord> records) {}

    private static Plan load(Path output) throws IOException {
        var meta = new Properties();
        try (var file = Files.newBufferedReader(output.resolve("plan.properties"))) { meta.load(file); }
        var file = output.resolve("command-plan.journal");
        String hash = hash(file);
        check(hash.equals(meta.getProperty("plan_sha256"))
                        && hash(output.resolve("source-commands.csv")).equals(meta.getProperty("source_commands_sha256")),
                "Planned commands or provenance changed");
        List<JournalRecord> records;
        try (var rows = Files.lines(file)) { records = rows.map(JournalCodec::decode).toList(); }
        int seed = Integer.parseInt(meta.getProperty("seed_records"));
        check(seed >= FUNDING_RECORDS && seed < records.size(), "Invalid seed boundary");
        for (int n = 0; n < records.size(); n++) check(records.get(n).seq() == n + 1, "Plan sequence is not contiguous");
        return new Plan(meta.getProperty("symbol"), seed, hash, meta.getProperty("ending_book_sha256"), records);
    }

    private record Fault(String phase, int seq) {
        static Fault parse(String rule, FsyncPolicy policy) {
            String[] parts = rule.split(":", -1);
            if (parts.length != 2 || (!parts[0].equals("after") && !parts[0].equals("before"))
                    || policy != FsyncPolicy.GROUP) throw new IllegalArgumentException("Faults require GROUP and before:seq or after:seq");
            return new Fault(parts[0], Integer.parseInt(parts[1]));
        }

        void halt(String point, long sequence) {
            if (phase.equals(point) && sequence >= seq) {
                System.out.println("FAULT " + point + " force, last applied sequence " + sequence);
                System.out.flush();
                Runtime.getRuntime().halt(77);
            }
        }
    }

    private static void run(Plan plan, Path output, FsyncPolicy policy, int batch, boolean seed, Fault fault) throws IOException {
        Files.createDirectories(output);
        try (var lockFile = FileChannel.open(output.resolve("writer.lock"), StandardOpenOption.CREATE, StandardOpenOption.WRITE);
             var lock = lockFile.tryLock()) {
            check(lock != null, "Another writer holds this replay directory");
            var report = output.resolve("report.json");
            var journal = output.resolve(JOURNAL);
            var binding = output.resolve("plan.sha256");
            if (Files.exists(binding)) {
                check(Files.readString(binding).strip().equals(plan.hash), "Run directory is bound to a different plan");
            } else {
                check(!Files.exists(report), "Run directory already contains a report without a plan binding");
                Files.writeString(binding, plan.hash + "\n", StandardOpenOption.CREATE_NEW);
            }
            Files.deleteIfExists(report);
            try {
                writeJson(report, execute(plan, journal, policy, batch, seed, fault));
            } catch (IOException | RuntimeException error) {
                writeJson(report, Map.of("status", "FAIL", "reason", error.toString(), "plan_sha256", plan.hash));
                throw error;
            }
        }
    }

    private static Map<String, Object> execute(Plan plan, Path file, FsyncPolicy policy, int batch, boolean seed, Fault fault)
            throws IOException {
        long recoveryStart = System.nanoTime();
        var timing = new TimedJournal(file, policy, plan.records);
        var postings = new ArrayList<Posting>();
        var batchNanos = new ArrayList<Long>();
        int limit = seed ? plan.seed : plan.records.size();
        long elapsed, recovery, resumed, discarded, bytesBefore;
        List<AccountView> accounts;
        String book;
        try (timing) {
            var recovered = TradingCore.recover(plan.symbol, timing, postings::add);
            var core = recovered.core();
            resumed = core.journalSequence();
            discarded = recovered.discardedLines();
            recovery = System.nanoTime() - recoveryStart;
            bytesBefore = Files.size(file);
            check(resumed <= limit, "Journal already extends beyond the requested boundary");
            if (fault != null) check(fault.seq > resumed && fault.seq <= limit, "Fault must target an unapplied sequence");
            long started = System.nanoTime();
            for (int first = Math.toIntExact(resumed); first < limit;) {
                long batchStart = System.nanoTime();
                int end = first + Math.min(batch, limit - first);
                for (; first < end; first++) apply(core, plan.records.get(first));
                if (fault != null) fault.halt("before", end);
                core.flush();
                if (fault != null) fault.halt("after", end);
                batchNanos.add(System.nanoTime() - batchStart);
            }
            elapsed = System.nanoTime() - started;
            accounts = core.accounts();
            var bids = core.openOrders(Side.BUY);
            var asks = core.openOrders(Side.SELL);
            reconcile(plan.records.subList(0, limit), postings, accounts, bids, asks);
            book = bookDigest(bids, asks);
            check(seed || book.equals(plan.endingBook), "Recovered ending book differs from the source-verified plan");
        }
        long applied = limit - resumed;
        return Map.ofEntries(Map.entry("status", "PASS"), Map.entry("symbol", plan.symbol),
                Map.entry("plan_sha256", plan.hash), Map.entry("policy", policy), Map.entry("batch_max", batch),
                Map.entry("recovered_prefix_records", resumed), Map.entry("recovery_ns", recovery),
                Map.entry("discarded_tail_lines", discarded), Map.entry("applied_records", applied),
                Map.entry("journal_records", limit), Map.entry("journal_bytes", Files.size(file)),
                Map.entry("new_journal_bytes", Files.size(file) - bytesBefore),
                Map.entry("timed_ns", elapsed), Map.entry("journal_append_ns", timing.appendNs),
                Map.entry("journal_flush_ns", timing.flushNs), Map.entry("force_count", timing.forces.size()),
                Map.entry("outside_journal_ns", elapsed - timing.appendNs - timing.flushNs),
                Map.entry("commit_batch_p99_ns", p99(batchNanos)),
                Map.entry("force_total_ns", timing.forces.stream().mapToLong(Long::longValue).sum()),
                Map.entry("force_p99_ns", p99(timing.forces)), Map.entry("ledger_postings", postings.size()),
                Map.entry("postings_sha256", digest(postings.toString())), Map.entry("ending_book_sha256", book),
                Map.entry("accounts", accounts.stream().map(ItchLedgerReplay::accountFields).toList()));
    }

    private static void apply(TradingCore core, JournalRecord command) {
        switch (command) {
            case JournalRecord.Deposit d -> core.deposit(d.accountId(), d.cash(), d.position());
            case JournalRecord.Place p -> core.place(p.command());
            case JournalRecord.Cancel c -> core.cancel(c.orderId(), c.clientId());
            case JournalRecord.Modify m -> core.modify(m.orderId(), m.clientId(), m.newPrice(), m.newQuantity());
        }
    }

    private static final class TimedJournal implements Journal {
        private final FileJournal file;
        private final List<JournalRecord> expected;
        final List<Long> forces = new ArrayList<>();
        long appendNs, flushNs;

        TimedJournal(Path path, FsyncPolicy policy, List<JournalRecord> expected) {
            this.file = new FileJournal(path, policy, forces::add);
            this.expected = expected;
        }

        @Override public void append(JournalRecord record) {
            verify(record);
            long start = System.nanoTime();
            file.append(record);
            appendNs += System.nanoTime() - start;
        }
        @Override public void flush() {
            long start = System.nanoTime();
            file.flush();
            flushNs += System.nanoTime() - start;
        }
        @Override public List<JournalRecord> readAll() {
            var recovered = file.readAll();
            recovered.forEach(this::verify);
            return recovered;
        }
        private void verify(JournalRecord record) {
            if (record.seq() <= 0 || record.seq() > expected.size()
                    || !expected.get((int) record.seq() - 1).equals(record)) {
                throw new IllegalStateException("Journal record differs from the fixed plan at sequence " + record.seq());
            }
        }
        @Override public int discardedLines() { return file.discardedLines(); }
        @Override public void close() { file.close(); }
    }

    private record PostingKey(long seq, String ref, String account, Asset asset, long amount) {}

    private static void reconcile(List<JournalRecord> records, List<Posting> postings, List<AccountView> accounts,
                                  List<OrderView> bids, List<OrderView> asks) {
        var expected = new ArrayList<PostingKey>();
        var totals = new HashMap<String, long[]>();
        for (var record : records) {
            switch (record) {
                case JournalRecord.Deposit d -> {
                    transfer(expected, totals, d.seq(), "D" + d.seq(), "EXTERNAL", d.accountId(), Asset.CASH, d.cash());
                    transfer(expected, totals, d.seq(), "D" + d.seq(), "EXTERNAL", d.accountId(), Asset.POSITION, d.position());
                }
                case JournalRecord.Place p -> p.trades().forEach(t -> settlement(expected, totals, p.seq(), t));
                case JournalRecord.Modify m -> m.trades().forEach(t -> settlement(expected, totals, m.seq(), t));
                case JournalRecord.Cancel ignored -> { }
            }
        }
        // Compare posting multisets. The journal's order and multiplicity are validated separately.
        var actual = postings.stream().map(p -> new PostingKey(p.sequence(), p.reference(), p.accountId(), p.asset(), p.amount())).toList();
        check(frequencies(actual).equals(frequencies(expected)), "Cash or inventory postings differ from the command plan");
        var frozen = new HashMap<String, long[]>();
        bids.forEach(o -> add(frozen, o.clientId(), Asset.CASH, Math.multiplyExact(o.price(), o.remainingQuantity())));
        asks.forEach(o -> add(frozen, o.clientId(), Asset.POSITION, o.remainingQuantity()));
        check(accounts.size() == totals.size() - 1, "Unexpected funded accounts");
        for (var account : accounts) {
            var balance = totals.get(account.accountId());
            var held = frozen.getOrDefault(account.accountId(), new long[2]);
            check(balance != null && account.cashTotal() == balance[0] && account.positionTotal() == balance[1]
                            && account.cashFrozen() == held[0] && account.positionFrozen() == held[1]
                            && account.cashAvailable() >= 0 && account.positionAvailable() >= 0,
                    "Cash, holdings or reservations differ for " + account.accountId());
        }
    }

    private static void settlement(List<PostingKey> expected, Map<String, long[]> totals, long seq, Trade trade) {
        long cash = Math.multiplyExact(trade.price(), trade.quantity());
        transfer(expected, totals, seq, "T" + trade.tradeId(), trade.buyClientId(), trade.sellClientId(), Asset.CASH, cash);
        transfer(expected, totals, seq, "T" + trade.tradeId(), trade.sellClientId(), trade.buyClientId(), Asset.POSITION, trade.quantity());
    }

    private static void transfer(List<PostingKey> expected, Map<String, long[]> totals, long seq, String ref,
                                 String from, String to, Asset asset, long amount) {
        expected.add(new PostingKey(seq, ref, from, asset, -amount));
        expected.add(new PostingKey(seq, ref, to, asset, amount));
        add(totals, from, asset, -amount);
        add(totals, to, asset, amount);
    }

    private static void add(Map<String, long[]> totals, String account, Asset asset, long amount) {
        var values = totals.computeIfAbsent(account, ignored -> new long[2]);
        int index = asset == Asset.CASH ? 0 : 1;
        values[index] = Math.addExact(values[index], amount);
    }

    private static Map<PostingKey, Integer> frequencies(List<PostingKey> postings) {
        var counts = new HashMap<PostingKey, Integer>();
        postings.forEach(p -> counts.merge(p, 1, Integer::sum));
        return counts;
    }

    private static void risk(Plan plan, Path output) throws IOException {
        String client = "limited-risk";
        Files.createDirectory(output);
        Path file = output.resolve(JOURNAL);
        var postings = new ArrayList<Posting>();
        var denials = new ArrayList<Map<String, Object>>();
        try (var journal = new FileJournal(file, FsyncPolicy.GROUP)) {
            var core = new TradingCore(plan.symbol, journal, postings::add);
            core.deposit(client, 0, 0);
            for (Side side : Side.values()) {
                var sample = plan.records.stream().filter(JournalRecord.Place.class::isInstance)
                        .map(JournalRecord.Place.class::cast).filter(p -> p.command().side() == side).findFirst().orElseThrow();
                var c = sample.command();
                var result = core.place(NewOrder.ioc(client, plan.symbol, side, c.price(), c.quantity()));
                String reason = side == Side.BUY ? "可用资金不足" : "可用持仓不足";
                check(result.order().status() == OrderStatus.REJECTED && result.trades().isEmpty()
                        && reason.equals(result.reason()), "Risk probe did not deny " + side);
                denials.add(Map.of("sample_sequence", sample.seq(), "side", side, "price_x10000", c.price(),
                        "shares", c.quantity(), "reason", reason));
            }
            core.flush();
        }
        try (var journal = new FileJournal(file, FsyncPolicy.GROUP)) {
            var recovered = new ArrayList<Posting>();
            var core = TradingCore.recover(plan.symbol, journal, recovered::add).core();
            check(core.journalSequence() == 3 && core.account(client).orElseThrow().equals(new AccountView(client, 0, 0, 0, 0))
                    && core.openOrders(Side.BUY).isEmpty() && core.openOrders(Side.SELL).isEmpty()
                    && postings.size() == 4 && postings.equals(recovered), "Risk rejection changed recovered financial state");
        }
        writeJson(output.resolve("report.json"), Map.of("status", "PASS", "plan_sha256", plan.hash, "rejections", denials));
    }

    private static Map<String, Object> depositFields(JournalRecord.Deposit d) {
        return Map.of("account", d.accountId(), "cash_x10000", d.cash(), "shares", d.position());
    }

    private static Map<String, Object> accountFields(AccountView a) {
        return Map.of("account", a.accountId(), "available_cash_x10000", a.cashAvailable(), "frozen_cash_x10000", a.cashFrozen(),
                "available_shares", a.positionAvailable(), "frozen_shares", a.positionFrozen());
    }

    private static long p99(List<Long> values) {
        if (values.isEmpty()) return 0;
        var sorted = values.stream().sorted().toList();
        return sorted.get((int) Math.ceil(sorted.size() * 0.99) - 1);
    }

    private static String bookDigest(List<OrderView> bids, List<OrderView> asks) { return digest(bids + "\n" + asks); }
    private static String digest(String value) {
        return HexFormat.of().formatHex(sha256().digest(value.getBytes(StandardCharsets.UTF_8)));
    }
    private static String hash(Path path) throws IOException {
        var digest = sha256();
        try (var input = new DigestInputStream(Files.newInputStream(path), digest)) {
            byte[] buffer = new byte[1 << 20];
            while (input.read(buffer) != -1) { }
        }
        return HexFormat.of().formatHex(digest.digest());
    }
    private static MessageDigest sha256() {
        try { return MessageDigest.getInstance("SHA-256"); }
        catch (NoSuchAlgorithmException error) { throw new IllegalStateException(error); }
    }
    private static void writeJson(Path path, Map<String, ?> fields) throws IOException {
        Files.writeString(path, ItchShadow.json(fields) + "\n");
    }
    private static void check(boolean condition, String message) {
        if (!condition) throw new IllegalStateException(message);
    }
}
