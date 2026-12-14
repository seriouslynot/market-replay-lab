import com.fredlin.trading.core.TradingCore;
import com.fredlin.trading.engine.Side;
import com.fredlin.trading.engine.Trade;
import com.fredlin.trading.journal.Journal;
import com.fredlin.trading.journal.JournalCodec;
import com.fredlin.trading.journal.JournalRecord;
import com.fredlin.trading.ledger.AccountView;

import java.io.BufferedReader;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.CRC32;

/** Bounded read-back of a completed replay shard, with full command replay for a selected symbol. */
public final class ItchJournalAudit {
    private static final long INITIAL_CASH = 100_000_000_000_000_000L;
    private static final long INITIAL_SHARES = 1_000_000_000_000L;
    private final Map<String, Balances> symbols = new HashMap<>();
    private final CRC32 crc = new CRC32();
    private final String selected;
    private TradingCore recovered;
    private JournalRecord expected;
    private long records, fills, deposits, ordinal, replayed, postings;
    private byte[] ascii = new byte[512];

    private ItchJournalAudit(String selected) { this.selected = selected; }

    private static final class Balances {
        long sequence;
        int epoch;
        long makerCash = INITIAL_CASH;
        long makerShares = INITIAL_SHARES;

        void next(int generation, long seq) throws IOException {
            if (generation != epoch) {
                require(generation == epoch + 1 && (epoch == 0 || sequence >= 2), "Invalid epoch transition");
                epoch = generation;
                sequence = 0;
            }
            require(seq == ++sequence, "Non-contiguous journal sequence");
        }

        void checkDeposit(JournalRecord.Deposit record) throws IOException {
            boolean maker = sequence == 1;
            require(sequence <= 2 && record.accountId().equals(maker ? ItchShadow.MAKER : ItchShadow.TAKER)
                    && record.cash() == (maker ? makerCash : 2 * INITIAL_CASH - makerCash)
                    && record.position() == (maker ? makerShares : 2 * INITIAL_SHARES - makerShares),
                    "Funding differs from preceding balances");
        }

        void settle(Trade trade) throws IOException {
            boolean makerBuys = trade.takerSide() == Side.SELL;
            require(trade.buyClientId().equals(makerBuys ? ItchShadow.MAKER : ItchShadow.TAKER)
                    && trade.sellClientId().equals(makerBuys ? ItchShadow.TAKER : ItchShadow.MAKER)
                    && trade.quantity() > 0 && trade.price() > 0, "Invalid counterparties or trade");
            long quantity = makerBuys ? trade.quantity() : -trade.quantity();
            makerShares = Math.addExact(makerShares, quantity);
            makerCash = Math.subtractExact(makerCash, Math.multiplyExact(trade.price(), quantity));
            require(makerShares >= 0 && makerShares <= 2 * INITIAL_SHARES
                    && makerCash >= 0 && makerCash <= 2 * INITIAL_CASH, "Invalid balances");
        }
    }

    private void replay(JournalRecord record, Balances balance) throws IOException {
        if (record.seq() == 1) {
            if (recovered != null) {
                for (var side : Side.values()) require(recovered.openOrders(side).isEmpty(), "Unreleased epoch orders");
            }
            recovered = new TradingCore(selected, new Journal() {
                @Override public void append(JournalRecord actual) {
                    if (!actual.equals(expected)) throw new IllegalStateException("Recovered command differs at " + actual.seq());
                }
                @Override public List<JournalRecord> readAll() { throw new UnsupportedOperationException(); }
            }, posting -> postings++);
        }
        expected = record;
        switch (record) {
            case JournalRecord.Deposit d -> recovered.deposit(d.accountId(), d.cash(), d.position());
            case JournalRecord.Place p -> recovered.place(p.command());
            case JournalRecord.Cancel c -> recovered.cancel(c.orderId(), c.clientId());
            case JournalRecord.Modify m -> recovered.modify(m.orderId(), m.clientId(), m.newPrice(), m.newQuantity());
        }
        if (++replayed % 4096 == 0) recovered.clearTerminalOrderHistory();
        if (record.seq() == 2 || record instanceof JournalRecord.Place p && !p.trades().isEmpty()) {
            checkAccounts(balance);
        }
    }

    private void checkAccounts(Balances balance) throws IOException {
        AccountView maker = recovered.account(ItchShadow.MAKER).orElseThrow();
        AccountView taker = recovered.account(ItchShadow.TAKER).orElseThrow();
        require(maker.cashTotal() == balance.makerCash && maker.positionTotal() == balance.makerShares
                && maker.cashTotal() + taker.cashTotal() == 2 * INITIAL_CASH
                && maker.positionTotal() + taker.positionTotal() == 2 * INITIAL_SHARES, "Recovered settlement mismatch");
    }

    private void accept(String line) throws IOException {
        int symbolEnd = line.indexOf('\t');
        int epochEnd = line.indexOf('\t', symbolEnd + 1);
        int start = line.indexOf('\t', epochEnd + 1) + 1;
        require(symbolEnd > 0 && epochEnd > symbolEnd && start > epochEnd, "Missing shard envelope");
        String symbol = line.substring(0, symbolEnd);
        int epoch = Integer.parseInt(line, symbolEnd + 1, epochEnd, 10);
        long frame = Long.parseLong(line, epochEnd + 1, start - 1, 10);
        require(frame > 0 && frame >= ordinal, "Source ordinal moved backwards");
        ordinal = frame;
        int seqEnd = line.indexOf('|', start);
        int end = line.length() - 9;
        require(seqEnd > start && end > seqEnd + 2 && line.charAt(end) == '|', "Malformed journal record");
        // Shard records contain ASCII client IDs and no rejection reasons. Reuse one CRC buffer.
        if (ascii.length < end - start) ascii = new byte[end - start];
        for (int i = start; i < end; i++) {
            char ch = line.charAt(i);
            require(ch < 128, "Unexpected non-ASCII record in funded replay");
            ascii[i - start] = (byte) ch;
        }
        crc.reset();
        crc.update(ascii, 0, end - start);
        require(crc.getValue() == Long.parseLong(line, end + 1, line.length(), 16), "CRC mismatch");
        var balance = symbols.computeIfAbsent(symbol, ignored -> new Balances());
        balance.next(epoch, Long.parseLong(line, start, seqEnd, 10));
        char type = line.charAt(seqEnd + 1);
        require((balance.sequence <= 2) == (type == 'D'), "Invalid deposit sequence");
        boolean fill = type == 'P' && line.startsWith("|IOC|", end - 4);
        boolean sample = selected.equals(symbol);
        if (type == 'D' || fill || sample) {
            var record = JournalCodec.decode(line.substring(start));
            if (record instanceof JournalRecord.Deposit deposit) {
                balance.checkDeposit(deposit);
                deposits++;
            } else if (fill) {
                var place = (JournalRecord.Place) record;
                require(place.trades().size() == 1 && place.command().symbol().equals(symbol), "Invalid IOC");
                balance.settle(place.trades().getFirst());
                fills++;
            }
            if (sample) replay(record, balance);
        }
        records++;
    }

    private void audit(Path file, long count) throws IOException {
        try (var channel = FileChannel.open(file)) {
            var tail = ByteBuffer.allocate(1);
            if (channel.size() != 0) {
                channel.read(tail, channel.size() - 1);
                require(tail.get(0) == '\n', "Incomplete final record");
            }
        }
        try (BufferedReader rows = Files.newBufferedReader(file)) {
            for (String line; (line = rows.readLine()) != null;) accept(line);
        } catch (IOException | RuntimeException error) {
            throw new IOException(file + " row " + (records + 1) + " frame " + ordinal, error);
        }
        require(records == count, "Unexpected journal length");
        for (var balance : symbols.values()) require(balance.sequence >= 2, "Incomplete funding");
        if (recovered != null) checkAccounts(symbols.get(selected));
        System.out.printf("%s,%d,%d,%d,%d,%d,%d,%d%n", file.getFileName(), records, deposits,
                fills, symbols.size(), replayed, postings, Files.size(file));
    }

    private static void require(boolean ok, String reason) throws IOException {
        if (!ok) throw new IOException(reason);
    }

    public static void main(String[] args) throws IOException {
        if (args.length != 3) throw new IllegalArgumentException("ItchJournalAudit shard expected-records sample-symbol");
        new ItchJournalAudit(args[2]).audit(Path.of(args[0]), Long.parseLong(args[1]));
    }
}
