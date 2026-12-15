# A faster full session with a slower stretch before the close

The second run finished **9 min 24 s earlier** on the JVM clock. Both builds produced the same eight journal files, down to the last byte. Between 15:30:51 and 15:48:40 ET the second run took **143.29 s longer** to read the same 40 million frames. Part of that gap came from a sharp acceleration in the baseline.

[Interactive chart](index.html) (open locally after cloning) · [43 checkpoints](checkpoints.csv) · [Original run](../itch-funded-day/README.md) · [Measurements](summary.json) · [Manifest](manifest.json)

## What changed across the day?

Both runs read the entire December 10, 2025 Nasdaq archive at full speed, with the same symbol assignment, eight workers, six decoder threads, a 9 GiB heap ceiling and a force after at most 8,192 journal records per worker. The timer includes decoding, funded matching, ledger operations, final forces and ending-book checks. The separate read-back ran after the timer stopped.

| Measurement | Baseline | Reusable encoder | Change |
| --- | ---: | ---: | ---: |
| Elapsed | 57m 18.26s | 47m 54.42s | −16.4% |
| Book updates/s | 242,366 | 289,908 | +19.6% |
| Journal records/s | 306,875 | 367,071 | +19.6% |
| JVM CPU seconds | 15,510 | 12,827 | −17.3% |
| GC pauses | 609.32 s | 452.46 s | −25.7% |
| Mean time per force | 5.07 ms | 4.94 ms | −2.6% |
| Peak process footprint | 9.48 GiB | 9.47 GiB | −0.1% |

The [encoder change](https://github.com/seriouslynot/java-trading-system/commit/33e546e4f01cdaa93aed92d3bc9b239f60df12da) reuses scratch space for text and checksum calculation. In a [separate ten-minute comparison](../itch-codec/README.md), workers allocated 46.14% fewer bytes. The lower CPU and pause totals here fit that explanation. The full-day runs did not measure allocation directly. Both forced 128,801 times and wrote 82,521,424,051 bytes. The cost of durable writes remained substantial.

## Why the gap widened near 15:30 ET

![Time to scan matching frame ranges before and across the close](late-session.png)

Read across each pair. The first two pairs each span 40 million frames. **Baseline time fell 44.1%** between these pairs, while **the new run took 24.2% longer**. The gap grew from 19.11 s to 143.29 s. The first slower 20-million-frame interval for the new run in this stretch already began at 15:08:03. By 15:54:42 the new run was ahead again on the next interval. The final pair includes the 16:00:02 peak and almost an hour of subsequent source time.

### Was there a sudden increase in work?

| Source range (ET) | Book updates | Visible executions (E) | Replacements (U) | Journal rows | Worker 7 rows |
| --- | ---: | ---: | ---: | ---: | ---: |
| 15:15:35–15:30:51 | 39,661,397 | 803,154 | 11,380,802 | 51,045,166 | 7,271,206 |
| 15:30:51–15:48:40 | 39,520,454 | 1,041,562 | 10,432,998 | 49,947,972 | 6,879,573 |

The mix shifted toward executions (+29.7%), which can trigger matching, settlement and ledger postings. Total updates, journal rows and worker 7 rows all fell. The busiest shard produced 1.10 times the mean rows, down from 1.14. Row counts measure volume, and an execution can cost more CPU than a cancellation. The identical input and output for each pair rule out a difference in message count between builds. The data does not establish a new hot symbol or a market-wide cancellation surge.

[Source message mix](messages.csv) · [Journal rows and bytes by worker](shards.csv) · [Per-second market activity](../itch-shadow-day/source-seconds.csv)

### What did the machine do during those 40 million frames?

| 15:30:51–15:48:40 ET | Baseline | Reusable encoder |
| --- | ---: | ---: |
| Book updates/s | 403,888 | 163,890 |
| Recorded GC pauses | 19.63 s | 36.57 s |
| Elapsed outside recorded pauses | 78.22 s | 204.57 s |
| Sampled JVM CPU use in cores | 5.60 | 4.05 |
| Resident memory of JVM and decoder | 4.14 GiB | 2.74 GiB |
| Host memory occupied by compressor | 6.16 GiB | 7.25 GiB |
| Host swap in use | 2.68 GiB | 4.52 GiB |

Only **16.94 s** of the gap coincides with extra GC pauses. **126.35 s** remains outside those pauses. The baseline used more CPU and held more memory resident than in its preceding interval (4.11 cores and 3.10 GiB). The new run stayed near four cores with less resident memory and higher system-wide compression and swap use. This pattern is consistent with different memory pressure and effective parallelism. Host swap use includes other applications. Neither log identifies JVM page-in time, disk latency per window or the reason for each worker wait.

The [reader](../../src/ItchShadowDay.java) dispatches in source order. Each worker owns four reusable 4,096-row batches. When all four are in use, the reader [waits for that worker](../../src/ItchBatchPool.java) before it can dispatch later messages for other symbols. Across the **whole file**, reader waits occupied 91.33% and 91.11% of elapsed time. Worker 7 accounted for 84.26% and 81.43% of those waits. This mechanism can amplify a slow worker. The counters have no interval timestamps, so the evidence cannot pin the 15:30 slowdown on worker 7, the encoder or a specific I/O stall. GC, waits and worker force times overlap.

[Aligned measurements](late-session.csv) · [Baseline process samples](../itch-funded-day/resources.csv) · [New process samples](resources.csv) · [GC log](gc.log) · [Run log](full.log)

## What matched?

The runs scanned 846,781,990 frames and 833,317,160 book updates across 12,114 directory symbols. All 43 source checkpoints and per-second book counts matched. All 15,953,991 comparable inferred IOC executions and all supported ending books passed. The source lacks customer balances and original aggressor instructions. The adapter uses synthetic funding and excludes 39 crossed-book executions, 526,133 price-override executions, hidden prints and auctions from that comparison. The report also records 8,143 unsupported order additions and 245 book rebuilds.

The 62.41-second audit read all 1,055,115,457 records, checked integrity and sequence, and re-executed 4,149,816 AAPL commands. The engine generated 63,914,836 ledger postings. Each new and old shard matched its recorded SHA-256 before the redundant local copies were retired. Only aggregate evidence is published.

[Replay](report.json) · [Audit](audit.json) · [Audit timing](audit.log) · [Checks](checks.json) · [Digests](journal-sha256.txt)

## Clocks and limits

Each build ran once. Dispatch instrumentation and host conditions also differed. Elapsed times use the same JVM monotonic boundary. The baseline external clock exceeded that boundary by 4,772.42 s. A later local power-log check found nine sleep intervals totaling approximately 4,799 s during that run. Sleep explains the scale of the discrepancy, with about 27 s of residual disagreement between measurements. The final wake preceded the late-session range. The second external timer measured 2,875.28 s with no recorded sleep.

Each checkpoint records the reader's position. Queued work may cross a boundary. The last interval includes draining the workers. A slower interval here measures offline throughput. Measuring real-time backlog or P99 requires a paced run.

The resource columns are sample means. The baseline sampled roughly every 10 s, the new host sampler every 15 s starting about 163 s into replay. The highlighted interval has 10 and 16 samples respectively. The new samples use elapsed time relative to the logged launch second. GC durations use JVM uptime and are clipped at interval boundaries. Sample alignment is approximate.

## Recheck the analysis

Run from this directory. The first two commands need only Python 3.9+ and the published files. Plotting requires Matplotlib.

```sh
python3 compare.py > /tmp/itch-late-session.csv
diff -u late-session.csv /tmp/itch-late-session.csv
python3 plot.py
```

For raw-input verification follow the [funded replay and audit](../../docs/itch-ledger-replay.md#full-session-with-sharded-journals) with the revisions in the manifest and zero shared batches. Use the [journal study](../itch-load-study/reproduce.md) to produce the one-based local type index. The scripts below count rows by source ordinal after checking the sorted journals with the audit. The interval excludes its starting ordinal and includes its ending ordinal.

```sh
python3 shard_rows.py "$DAY" > /tmp/itch-shards.csv
diff -u shards.csv /tmp/itch-shards.csv
python3 mix.py "$CHECK/types.bin" > /tmp/itch-messages.csv
diff -u messages.csv /tmp/itch-messages.csv
```
