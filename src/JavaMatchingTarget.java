import com.fredlin.trading.engine.EngineLimits;
import com.fredlin.trading.engine.MatchingEngine;
import com.fredlin.trading.engine.NewOrder;
import com.fredlin.trading.engine.Side;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;

/** Optional Java engine adapter. Input contains scenario inputs only, never venue expectations. */
public final class JavaMatchingTarget {
    public static void main(String[] args) throws Exception {
        var input = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        for (String line; (line = input.readLine()) != null;) {
            var fields = line.split("\t", -1);
            if (fields.length != 5) throw new IllegalArgumentException("Expected five scenario columns");
            String id = fields[0];
            var side = Side.valueOf(fields[1]);
            long price = Long.parseLong(fields[2]);
            long makerLots = Long.parseLong(fields[3]);
            long takeLots = Long.parseLong(fields[4]);
            if (takeLots > EngineLimits.MAX_QUANTITY || price > EngineLimits.MAX_PRICE) {
                System.out.println(id + "\tUNSUPPORTED");
                continue;
            }
            var engine = new MatchingEngine("SHADOW");
            var maker = engine.place(NewOrder.limit("MAKER", "SHADOW", side, price,
                    Math.min(makerLots, EngineLimits.MAX_QUANTITY)));
            if (!maker.accepted()) throw new IllegalStateException("Valid maker order was rejected");
            // The public match supplies size. Its price is held out and checked by the caller.
            long limit = side == Side.SELL ? EngineLimits.MAX_PRICE : 1;
            var result = engine.place(NewOrder.ioc("TAKER", "SHADOW", side.opposite(), limit, takeLots));
            var trades = result.trades();
            if (trades.size() != 1) {
                System.out.println(id + "\tNO_SINGLE_FILL");
                continue;
            }
            var trade = trades.getFirst();
            System.out.printf("%s\t%s\t%d\t%d%n", id, side, trade.price(), trade.quantity());
        }
    }
}
