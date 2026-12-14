# Terminal cache eviction at the Nasdaq close

Both runs covered the same Nasdaq TotalView-ITCH window on December 10, 2025 from **15:35 to 16:05 ET at 1×**. They used the [default benchmark machine](../README.md), Temurin 21.0.2, 3 GiB initial and 8 GiB maximum Java heap, G1, six rapidgzip threads, eight Java workers, and the same symbol weights and adaptive terminal budget. The comparison reuses the previously recorded baseline. Each run covered the same 1,800 market seconds. [Baseline](../itch-shadow-1x/README.md)

The only processing change was how the replay handles the terminal-order threshold. The baseline replaced the symbol's engine and reinserted its live orders. The revised runner clears the terminal lookup map on the owning thread. It retains the live order book, quantities, queue order and sequence IDs. This comparison keeps the threshold policy, pacing and per-symbol routing unchanged. [Engine change](https://github.com/seriouslynot/java-trading-system/commit/43f99ea44fd916f7f25cbece5afa67b209e0a291) · [Replay change](https://github.com/seriouslynot/market-replay-lab/commit/5a9fa03e1d0b43f71807fed1a3d6e431a1cbfe4a)

| Measure | Before | After | Change |
| --- | ---: | ---: | ---: |
| Highest backlog at a millisecond boundary | 5,256,124 | 3,888,899 | 26.0% lower |
| Backlog at the end of 16:00:02 ET | 5,124,191 | 3,777,538 | 26.3% lower |
| All-window P99 lag upper bound | 30.065 s | 17.180 s | 42.9% lower |
| 16:00:02 ET P99 lag upper bound | 30.065 s | 21.475 s | 28.6% lower |
| Exact maximum lag | 28.980 s | 17.615 s | 39.2% lower |
| Backlog at the 16:05 deadline | 1 | 1 | Unchanged |
| Drain after the 16:05 deadline | 51.65 ms | 53.04 ms | 2.7% higher |
| Cache-triggered order-book rebuilds | 16,175 | 0 | 100.0% lower |
| All live-book rebuilds | 16,186 | 11 | 99.9% lower |
| Java place calls | 78,405,856 | 48,416,120 | 38.2% lower |
| Reader blocked waiting for a worker buffer | 100.27 s | 53.94 s | 46.2% lower |
| Cumulative GC pause time | 78.78 s | 56.61 s | 28.1% lower |
| Longest GC pause | 10967.83 ms | 1291.66 ms | 88.2% lower |
| Full GC pauses | 1 | 0 | 100.0% lower |

The revised run performed **16,175 terminal-history evictions**. Remaining book rebuilds were outside that cache path. Latency percentiles use the same histogram upper bounds in both runs. The GC pause totals use JVM uptime and the recorded preparation duration to select the timed interval. Wall time includes intentional market pacing.

The closing backlog returned to at most 100 updates by the end of **16:00:22 ET**, ten seconds earlier than the baseline. The peak itself was still larger than the measured processing rate. In the second starting at 16:00:02, 1,752,467 updates became due and 200,839 completed, including work scheduled in earlier seconds. The revised run removed the long full-GC halt and retained a substantial burst backlog.

**Correctness matched.** The independently scanned input and both runs agreed on every one of the **1,800** per-second order-book counts. Both runs applied **81,976,477** book updates, passed all **3,012,685** comparable maker executions with zero mismatches, and matched **12,100** ending books. The same **14** crossed ending books were outside comparison. The measured input archive SHA-256 matched the baseline manifest.

![Before and after near the close and total GC pause time](comparison.png)

**How to read the chart.** The baseline's backlog curve flattens around the long GC stop. With terminal eviction, the queue drains sooner and the lag crest is lower. The remaining crest shows that the traffic burst still exceeds the matcher’s instantaneous processing rate.

- [Measured output](report.json)
- [Machine-readable comparison and 15:50 / 16:00:02 breakdown](comparison.json)
- [Per-second data](timed-seconds.csv) · [GC log](gc.log) · [Run log](run.log)
- [Replay instructions](../../docs/itch-shadow-day.md#measure-a-peak-at-1)
