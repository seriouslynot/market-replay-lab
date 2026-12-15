# Does extra dispatch capacity relieve a busy worker?

**Leave the shared reserve disabled by default.** This two-run comparison on the 14:33–14:43 ET window of December 10, 2025 reduced the reader's wait for W7 but increased total elapsed time by 33.87 seconds. Both runs used eight matching workers and identical original symbol assignments. Only the treatment could borrow extra batches. The fixed route came from the previous full-day profile. Borrowing responds to current occupancy and uses no symbol predictions.

| Full-speed measurement | A · four private batches each | B · same plus 64 shared |
| --- | ---: | ---: |
| Timed seconds through the final journal force | 122.79 | 156.67 |
| Book updates/s | 505,573 | 396,258 |
| Reader wait for W7, seconds | 114.52 | 105.20 |
| Reader wait for all other workers, seconds | 1.37 | 42.78 |
| Reader wait for any destination, seconds | 115.89 | 147.97 |
| Wait episodes | 2,320 | 4,495 |
| Mean worker wait for input, seconds | 10.67 | 12.79 |
| Tail after reading the final frame, seconds | 0.20 | 0.75 |
| Process CPU in core equivalents | 4.75 | 4.51 |
| GC collection time, seconds | 28.16 | 33.40 |
| Mean journal force, ms | 5.06 | 5.18 |

## Where the wait went

The dispatcher normally stops at a destination that has no available buffer. In the experiment it can draw from one shared reserve and continue feeding other destinations. Each worker processes its queue in FIFO order. With four private credits per worker and 64 extra credits, the total payload bound rises from 32 to 96 batches. The additional arrays cost 14 MiB in this runner. Exhausting both budgets still applies backpressure. The design absorbs temporary skew and makes no guarantee against a sustained bottleneck.

B borrowed 4,748 batches and reached all 64 outstanding. W7 used 2,237 loans and reached 67 queued batches. It received exactly the same 9,177,837 frames in both runs. The reader spent 9.32 fewer seconds waiting for W7, while its waits for other workers rose by 41.40 seconds. The mean time workers spent waiting for another data block also rose. The extra 0.55 seconds of final drain explains only a small part of the difference. Reader waits, worker waits, GC and force times can overlap.

This is one fixed-first pair on one busy window. The observed throughput change was **−21.62%**. Run order, machine conditions, synchronization in the new pool, and GC remain possible contributors. The comparison cannot establish what caused earlier reassignment results. A reverse-order repeat and per-worker CPU measurements would help distinguish scheduling effects. There was no real-time pacing or arrival-latency measurement.

## Allocation evidence

Java Flight Recorder collected 9,928 and 12,939 allocation samples on the worker threads. Assigning each sample to the nearest application method in the stack, four JournalCodec methods (row, encode, trades and crc) accounted for about **50.16%** and **47.53%** of weighted allocation volume. EngineLimits.validId accounted for 12.05% and 12.26%. A useful next comparison would reduce temporary objects in text encoding, preserve record bytes and checksums, and repeat the hash checks. These allocation shares do not predict a speedup.

## Correctness and scope

Each run applied 62,081,195 visible updates, matched 814,190 of 814,190 comparable executions, wrote 81,864,081 timed journal records, performed 10,000 forces and produced 3,256,784 postings. Price-override executions, auctions and hidden trades retain the [original exclusions](../itch-worker-trials/README.md). Both runs checked 12,092 ending books with 22 uncomparable. All 16 full journal digests matched the earlier audited reference, including seed and finalization. Temporary journals were released. The two test suites passed 14 tests including deterministic pool exhaustion, release across workers, error propagation and FIFO replay.

[Metrics](metrics.csv) · [A report](fixed.json) · [B report](shared.json) · [A allocations](fixed-allocations.csv) · [B allocations](shared-allocations.csv) · [Reproduce](reproduce.md) · [Pool implementation](../../src/ItchBatchPool.java)
