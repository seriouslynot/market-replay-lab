# Full-session matching performance

The input is the complete Nasdaq TotalView-ITCH session for December 10, 2025. The runner reads all directory entries and delivers each symbol's ordered visible book updates to its own `MatchingEngine`. The reference-order probe compares locally selected makers with the exchange's observable records. The engine build is `2ae1ee0`. Decompression and matching use CPU threads. [Benchmark environment](../README.md)

The [full-speed terminal-cache comparison](../itch-shadow-full-eviction/README.md) uses this weighted run as its baseline.

## Completed full-session run

The weighted run reached the Nasdaq end-of-messages frame and validated the gzip decoder's exit. An independent audit agreed on the complete number of source frames, stock locates and book updates, including the book-update count for every source second.

| Measurement | Observed |
| --- | ---: |
| Source frames consumed and session verified | 846,781,990 |
| Directory locates | 12,114 |
| Source book-update messages | 833,317,160 |
| Java place / cancel / modify / IOC calls | 805,348,333 / 506,268,994 / 13,249,352 / 15,953,991 |
| Comparable E records | 15,953,991 / 16,480,163 visible E+C (96.81%) |
| Maker comparisons matched / different | 15,953,991 / 0 |
| Ending books matched / uncomparable / mismatched | 12,114 / 0 / 0 |
| Replay wall time | 50 min 36.06 s |
| Average source book updates / wall second | 274,473 |
| Exchange-clock book-update peak | 1,752,467 at 16:00:02 ET |
| Java CPU time / average busy Java cores | 13831.85 s / 4.56 |
| Highest sampled Java used heap | 7.73 GiB |
| Peak footprint reported by macOS time | 8.33 GiB |
| Process tree user + system CPU / average busy cores | 14,093.61 s / 4.64 |

The report status is **PASS**. 7,139,570 non-displayed P prints and 24,350 auction Q prints are reported separately.

Skipped E probes include 39 crossed books, 0 non-trading states and 0 affected by engine limits. The adapter performed 189,245 terminal-cache reseeds and quarantined 0 symbols.

![Market-session book peaks from 08:30 to 17:00 ET and wall-clock matching progress](m5-full-session.png)

**How to read the chart.** The upper panel follows the exchange clock. The lower panel follows elapsed time on the replay machine. A flatter section in the lower panel means fewer frames were processed per wall-clock second. Both runs reached 160 million frames, so their elapsed times can be compared there. The fixed-partition run was stopped early.

In the completed run, the reader spent 2,628.85 seconds waiting for workers to recycle input batches, about 86.6% of the matching wall time. The busiest worker by update count processed 120.14 million updates and the lightest processed 96.23 million, a 1.25× ratio. The reader still spent roughly 823.30 seconds waiting on its most constrained worker. The matching path averaged 4.64 busy CPU cores across the process tree, including decompression. These observations motivate measuring the cost of each symbol and moving from fixed worker ownership to more virtual shards.

[Full matching report](full-session.json) · [Independent source-count audit](full-session-audit.json) · [Wall-clock run log](full-session.log) · [Market-time updates by second](source-seconds.csv) · [Input manifest](manifest.json)

## What the first run showed

The initial full-session job used eight fixed modulo partitions, six rapidgzip threads and a 2,000-terminal-order reseed threshold per symbol. At 364.060 seconds it had scanned 160,000,000 frames and routed 156,812,447 order-book updates. The job was stopped before the end of the archive at 443.92 seconds of process elapsed time, after collecting diagnostics. Those times describe an incomplete run.

A JVM stack sample showed the reader waiting for a free batch. Six of the eight matching workers were waiting on empty queues at the same instant. One active worker was inside an ordinary cancel, and another was rebuilding a live book after reaching its terminal-order threshold. The JVM had roughly 7.1 GiB in use against an 8 GiB heap. In the opening preview, the busiest worker received 7.85 million book updates and the lightest received 3.57 million. The application was backpressured by uneven work and used much of its heap on matching and rebuild state.

The revised runner assigns whole symbols to worker partitions using trade-print counts from the source profile. This preserves event order within a symbol and uses a proxy for the cost of updating its book. It gives larger live books a larger terminal-order budget before reseeding, up to the engine's existing retention cap, and repairs only the affected suffix of an out-of-order price queue. This preserves more live orders across the cleanup at the cost of keeping more terminal views until the next reseed. Actual throughput still depends on the busiest shard and memory pressure.

## Opening-window control

Both runs scanned the prefix ending at 09:35:00 ET and routed 42,599,617 visible book updates across 12,114 directory entries. Both produced 518,699 matching probes with zero discrepancies. Both matched 12,087 ending books and marked 27 crossed ending books as uncomparable.

| Measurement | Fixed modulo and cache threshold | Weighted partitions and adaptive cache |
| --- | ---: | ---: |
| Wall time for scan and matching | 36.604 s | 38.302 s |
| Terminal-cache reseeds | 8,091 | 6,355 |
| Java place calls, including reseeded orders | 58,656,492 | 29,875,109 |
| Java cancel calls | 20,694,674 | 20,670,190 |
| Largest / smallest shard by visible updates | 2.20× | 1.56× |
| Largest reader wait attributed to one shard | 14.73 s | 10.37 s |

The changes reduced place calls by about 49% and narrowed the distribution of updates across shards. The preview ran about 1.70 seconds longer. The fixed run used a 1 GiB initial and 7 GiB maximum heap. The revised run used a 3 GiB initial and 8 GiB maximum heap and explicitly enabled gzip CRC verification. These measurements show equivalent matching results and less reseeding work. A controlled test is needed to isolate the effect of each change on elapsed time.

## Improvement plan

1. Measure each shard's processing time, backlog and wait on every statistics interval. Add per-symbol engine command and reseed counts. Use that cost to select shard weights, and compare them with trade-print weights on an identical copy of the tape.
2. Compare fixed and adaptive terminal budgets with identical CRC verification, worker counts and JVM options. Capture GC pause time, post-GC live heap and resident memory. Repeat each opening-window run and keep the ordered source and matching results as the correctness control.
3. Test more virtual shards on a shared worker pool while serializing each symbol's batches. Measure whether this reduces the idle time observed when the hottest fixed partitions block the reader.
4. Discuss an explicit replay retention setting for the engine if reseeding remains expensive. Any implementation needs to preserve existing query behavior with the default production configuration and report the replay setting with the performance result.
5. Run 1× arrival-rate checks through the matching core around the closing book-update peak and the late-session trade-count peak. Record admitted and completed work, queue age, P99 dispatch-to-completion delay and the backlog remaining at the end of the window.

The complete-session wall-clock throughput and these 1× measurements answer different questions. The fastest offline run measures end-to-end compute capacity for the available tape. A paced run measures whether the receiver catches up with the bursts on the market clock.

The [30-minute 1× measurement](../itch-shadow-1x/README.md) covers both late-session peaks through the Java matching core.
