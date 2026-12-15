import java.io.IOException;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** Force a stall without depending on disk speed, GC or thread scheduling. */
public final class ItchBatchPoolTest {
    public static void main(String[] args) throws Exception {
        var pool = new ItchBatchPool<>(1, Object::new);
        var hot = pool.new Port(1, Object::new);
        var other = pool.new Port(1, Object::new);
        Object first = hot.acquire(() -> {});
        Object next = hot.acquire(() -> {});
        Object independent = other.acquire(() -> {});
        if (hot.loans != 1 || pool.peak() != 1 || next == first || independent == next)
            throw new AssertionError("A busy owner consumed another owner's private quota");
        var entered = new CountDownLatch(1);
        try (var executor = Executors.newSingleThreadExecutor()) {
            var waiting = executor.submit(() -> other.acquire(entered::countDown));
            try {
                if (!entered.await(2,TimeUnit.SECONDS) || waiting.isDone())
                    throw new AssertionError("Missing backpressure");
                hot.release(first);
                Object reused = waiting.get(2,TimeUnit.SECONDS);
                if (reused != first || other.stalls != 1 || other.loans != 1)
                    throw new AssertionError("Release failed to wake the waiting port");
                other.release(independent);
                other.release(reused);
                hot.release(next);
            } finally {
                waiting.cancel(true);
            }
        }
        pool.resetPeak();
        Object one = hot.acquire(() -> {});
        Object two = hot.acquire(() -> {});
        try {
            hot.acquire(() -> { throw new IOException("failed worker"); });
            throw new AssertionError("Failure hidden");
        } catch (IOException expected) {
            if (!"failed worker".equals(expected.getMessage())) throw expected;
        }
        hot.release(one);
        hot.release(two);
        pool.resetPeak();
    }
}
