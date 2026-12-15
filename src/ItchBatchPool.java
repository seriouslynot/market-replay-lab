import java.io.IOException;
import java.util.ArrayDeque;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

/** One dispatcher, one FIFO consumer per port. Credits beyond the private quota float between ports. */
final class ItchBatchPool<T> {
    @FunctionalInterface interface Check { void run() throws IOException; }

    private final ArrayDeque<T> shared = new ArrayDeque<>();
    final int capacity;
    private int peak;

    static int configured() {
        int count = Integer.parseInt(System.getProperty("itch.shadow.sharedBatches", "0"));
        if (count < 0 || count > 512) throw new IllegalArgumentException("Use 0 to 512 shared batches");
        return count;
    }

    ItchBatchPool(int capacity, Supplier<T> factory) {
        this.capacity = capacity;
        for (int i=0; i<capacity; i++) shared.addLast(factory.get());
    }

    // Called only after all queues have drained.
    synchronized void resetPeak() {
        if (shared.size() != capacity) throw new IllegalStateException("Shared batches still outstanding");
        peak = 0;
    }

    synchronized int peak() { return peak; }

    final class Port {
        private final ArrayBlockingQueue<T> local;
        private int borrowed;
        long loans, stalls, waitNs;

        Port(int quota, Supplier<T> factory) {
            local = new ArrayBlockingQueue<>(quota);
            for (int i=0; i<quota; i++) local.add(factory.get());
        }

        T acquire(Check check) throws IOException, InterruptedException {
            T item = local.poll();
            if (item != null) return item;
            if (capacity == 0) {
                long start = System.nanoTime();
                do {
                    check.run();
                    item = local.poll(100, TimeUnit.MILLISECONDS);
                } while (item == null);
                stalls++;
                waitNs += System.nanoTime()-start;
                return item;
            }
            synchronized (ItchBatchPool.this) {
                long start = 0;
                while (true) {
                    check.run();
                    item = local.poll();
                    if (item == null && !shared.isEmpty()) {
                        item = shared.removeFirst();
                        borrowed++;
                        loans++;
                        peak = Math.max(peak, capacity - shared.size());
                    }
                    if (item != null) {
                        if (start != 0) waitNs += System.nanoTime()-start;
                        return item;
                    }
                    if (start == 0) { start = System.nanoTime(); stalls++; }
                    ItchBatchPool.this.wait(100);
                }
            }
        }

        void release(T item) {
            if (capacity == 0) { local.add(item); return; }
            synchronized (ItchBatchPool.this) {
                // Repay outstanding credits first. All payload buffers are interchangeable.
                if (borrowed > 0) {
                    borrowed--;
                    shared.addLast(item);
                } else {
                    local.add(item);
                }
                ItchBatchPool.this.notifyAll();
            }
        }

        void resetMetrics() { loans = stalls = waitNs = 0; }
    }
}
