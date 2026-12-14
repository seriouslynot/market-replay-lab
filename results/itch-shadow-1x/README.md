# Nasdaq closing peaks through Java MatchingEngine at 1×

This run replayed the December 10, 2025 Nasdaq ITCH archive from 15:35 to 16:05 ET with eight matching workers and six rapidgzip threads. The prefix restored 3,860,136 visible orders in 42.04 seconds before the clock started. The complete command took 30 minutes and 42.89 seconds. [Benchmark environment](../README.md)

**Correctness passed. Peak-time lag is still measurable in seconds.** The independent input scan agreed on all 1,800 seconds. The engine applied all 81,976,477 scheduled book updates and all 3,012,685 comparable executions matched. Ending comparison covered 12,100 books. The other 14 were crossed at the selected end time. One update was pending at the 16:05 deadline and completed 51.65 ms later.

| Exchange-clock second | Scheduled book updates | Completed in that second | Remaining backlog at second end | P99 lag upper bound for updates due that second |
| --- | ---: | ---: | ---: | ---: |
| 15:50:00 · trade-print peak | 576,451 | 238,309 | 355,973 | 2.68 s |
| 16:00:02 · book-update peak | 1,752,467 | 142,950 | 5,124,191 | 30.06 s |

Completions in a clock second can include updates scheduled during an earlier second. Lag starts at the original due time and includes 1 ms pacing and waiting behind earlier work. The reported P99 values are upper bounds from histograms. The exact maximum measured lag was 28.98 seconds.

The 15:50 wave returned to fewer than 100 pending updates by the end of 15:50:06. The closing wave reached 5,256,124 pending updates at a millisecond boundary in 16:00:03. It returned to fewer than 100 by the end of 16:00:32. New live arrivals can leave a small residual at a second boundary even after a large wave has drained.

![Scheduled and completed updates, backlog, and latency around both peaks](performance.png)

**How to read the chart.** The 15:50 arrival spike leaves a small backlog compared with the closing burst. At the close, completed work falls behind arrivals and the gap accumulates in the middle plot. The later completion spike is the engine catching up after arrivals drop. Read the lag panel by source due time to see how long the updates caught in that backlog waited.

## What to optimize

[Closing-burst bottleneck analysis](bottleneck-analysis.md) separates the initial capacity shortfall, the full-GC interruption, and the extra work from terminal-cache reloads.

The [terminal-cache eviction follow-up](../itch-shadow-cache-eviction/README.md) records the before-and-after run with the same 1× input window.

The JVM reached its 8 GiB heap limit around the close and logged an evacuation failure, followed by a 10.968-second full GC pause. Separately, the adapter rebuilt an engine to clear retained terminal orders 16,175 times during the window. The reader spent 100.27 seconds waiting for a worker buffer. These observations make memory churn and hot-shard work concrete candidates for reduction. The measurements do not assign the full 28.98 seconds of maximum lag to either cause.

The first change to test is bounded retention of terminal orders for replay so the adapter can release completed orders without reinstalling live ones. Compare the same peak on the same JVM and hardware and track GC pauses, maximum backlog and delay to catch up, with the same order-by-order comparison. Use per-symbol processing time to revise shard weights if queue delays remain large.

The earlier offline optimization reached the same 160 million frame checkpoint in 271.84 seconds, down from 364.06 seconds, a 25.3% reduction in elapsed time. Aggressive cache management and partitioning changed together in that experiment. The earlier 09:35 opening control also ran 1.70 seconds longer with the revised configuration despite 49% fewer Java place calls. This report is the first 1× Java matching measurement for this 30-minute window, so it establishes a reference for peak lag.

- [Reproduction instructions for this baseline revision](https://github.com/seriouslynot/market-replay-lab/blob/e91bceae9e0d8722291e0f8bc70438af28bcdb73/docs/itch-shadow-day.md#measure-a-peak-at-1)
- [Matching report](report.json)
- [Source reconciliation and peak audit](audit.json)
- [Per-second results](timed-seconds.csv)
- [Execution log](paced-30m.log) and [GC log](paced-30m-gc.log)
