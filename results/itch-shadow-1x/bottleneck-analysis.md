# Why the Nasdaq closing burst backed up

The 15:35–16:05 ET replay processed all 81,976,477 book updates and matched all 3,012,685 comparable executions. The limiting result was latency around the close. Backlog reached 5,256,124 at a millisecond boundary and the longest measured update lag was 28.98 seconds. The measurements below refer to the paced Java matching run on the M5. [Run report](report.json)

![Scheduled arrivals, worker completions and backlog around the Nasdaq close](close-bottleneck.png)

## What happened, in order

| Clock interval (ET, end excluded) | Due updates | Completed updates | Backlog at end |
| --- | ---: | ---: | ---: |
| 15:59:45–16:00:00 | 2,722,053 | 1,765,283 | 996,207 |
| 16:00:00–16:00:03 | 4,522,261 | 394,277 | 5,124,191 |
| 16:00:03–16:00:17 | 524,577 | 2,060,053 | 3,588,715 |
| 16:00:17–16:00:27 | 28,793 | 0 | 3,617,508 |
| 16:00:27–16:00:33 | 26,540 | 3,644,026 | 22 |

**The workload first outran the consumers.** Almost one million updates were pending before 16:00. At the close another 4.52 million became due in three seconds, while the workers completed 394,277. The highest backlog was reached during the second starting 16:00:03. That buildup preceded the full GC pause.

**The JVM then stopped processing while it was catching up.** The GC log shows an evacuation failure at the 8 GiB heap ceiling and a 10.968-second full compaction, which brought the used heap from 8,192 MiB to 4,015 MiB. Its JVM-uptime timestamp overlaps the ten whole exchange-clock seconds with zero completions. More than 3.5 million updates were already waiting when that interval began. Afterward the workers completed 3.64 million updates in six seconds, as the source rate fell. JVM uptime and the replay clock have a small origin offset, so the zero-completion interval is measured separately from the GC duration. [Per-second measurements](timed-seconds.csv) · [GC log](paced-30m-gc.log)

## Where the extra work comes from

**Terminal history currently triggers a live-book reload.** The adapter can reach its terminal-order budget in the middle of a burst. It then replaces that symbol's engine and places its live orders again. During the timed window there were **16,175 terminal-cache reloads** out of 16,186 rebuilds. There were 78,405,856 Java place calls. The source's adds and replacements account for at most 48,418,242 first placements, so **at least 29,987,614 place calls, or 38.2%, were additional placements**. The initial warm-up is outside these counts. The engine used 131,962,682 place, cancel, modify and IOC calls overall, or 1.61 commands per source book update. The run has no allocation profile or rebuild-duration timer, so the share of CPU time and GC pressure attributable to reloads is still an open measurement. [Command counts](report.json) · [Reload implementation](../../src/ItchShadow.java#L233)

**Fixed shard ownership propagates a slow worker back to the reader.** A full worker buffer pool blocks the single reader before it can dispatch later symbols. Across the 30 minutes, the reader spent **100.27 seconds** in buffer acquisition, or **5.6%** of the source-clock window. Worker 6 accounted for 22.81 seconds of that wait with 10.75 million updates. Worker 7 received more updates, 11.10 million, yet accounted for 13.03 seconds of wait. Total update count is a poor proxy for the most expensive moments on a shard. These aggregate waits include time during JVM pauses, so they measure backpressure and cannot apportion the idle time to matching, queueing or GC. [Worker metrics](report.json) · [Batch acquisition](../../src/ItchShadowDay.java#L119)

The worker design is sound as a correctness baseline. A stock locate has one owner, so order-book mutations stay in source order. Reusing four bounded buffers per worker limits queued memory. The performance weak spot is making those buffers private to each fixed worker while the reader is shared. A hot shard can stop unrelated symbols at dispatch. The reported backlog counts all updates due by that time minus completions, including updates still unread in the archive. A bounded shared staging area can let unrelated symbols advance, while each symbol still has a single writer. Improving the processing rate of one hot symbol requires reducing its own work.

## Optimization order

1. **Separate terminal retention from live-book lifetime.** Give replay an explicit bounded terminal history inside the engine and keep the default production query behavior. Preserve order identities and each symbol's existing live queue. The replay checks the filled maker immediately after IOC, so preserve that observation with the existing maker-update callback or sufficient retention. The intended savings are repeated placements and their allocations. Measure reload count, Java commands, heap after GC and pause time to quantify the effect.
2. **Then address the remaining shard bottleneck.** Record per-symbol apply time and reload time, and bucket reader waits by market second. Compare work-based weights on the same close window. If one queue still blocks unrelated symbols, test a bounded shared buffer with serial processing for each symbol.
3. **Run a controlled before-and-after test on one representative peak.** Use the same starting book, market timestamps, JDK, heap, collector and worker count for both versions. Report peak backlog, time to return below 100 pending updates, P99 and maximum lag, and GC pause duration. Verify the same counts and maker comparisons. A larger heap or another collector can be tested separately after the retention change.

The **25.3% elapsed-time improvement** previously observed at the 160-million-frame offline checkpoint came from a different replay mode. This analysis establishes the causes visible in the 1× logs and the next optimization targets. A 1× improvement percentage requires the controlled comparison above. [Offline checkpoint](../itch-shadow-day/README.md)

## Code and settings used in the measurement

- [Worker, queues, and stock-locate routing](../../src/ItchShadowDay.java#L63)
- [Order lifecycle and terminal-cache reload](../../src/ItchShadow.java#L110)
- [Scheduled arrivals, completion accounting, and latency](../../src/ItchReplayTiming.java)
- [Tests for warm-up, paced timing, and single-writer order](../../tests/test_shadow.py)

The benchmark used Temurin 21.0.2 with the engine JAR built from [java-trading-system revision `2ae1ee0`](https://github.com/seriouslynot/java-trading-system/commit/2ae1ee0). The [compile command and weight-profile generation](../../docs/itch-shadow-day.md#reproduce) produce the classes and `day-symbols.csv`. The measured invocation below uses variables for local paths. `CLASSES` is the output class directory, `ENGINE_JAR` is the compiled core JAR, and `OUT` is a fresh result directory with an existing parent. `RAPIDGZIP` points to rapidgzip 0.16.2.

```sh
java -Ditch.shadow.startEt=15:35:00 \
  -Ditch.shadow.adaptiveCache=true \
  -Ditch.shadow.weightFile="$WEIGHTS" \
  -Xms3g -Xmx8g -XX:+UseG1GC -Xlog:gc:file="$GC_LOG" \
  -cp "$CLASSES:$ENGINE_JAR" ItchShadowDay "$ARCHIVE" "$OUT" \
  2ae1ee0 8 2000 "$RAPIDGZIP" 6 16:05:00
```
