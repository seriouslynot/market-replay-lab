# Nasdaq Closing Bell Book Replay

This replay covers **15:57:32–16:02:32 Eastern** on December 10, 2025, centered on the full-archive maximum of **1,752,467 visible-book updates** in the second starting **16:00:02**. The input was `S121025-v50.txt.gz`, SHA-256 `5a64714a79df1b5ea987b66e12d70005beeefe1cf6cea8c151d1adc842275741`. It used a 5 GiB maximum Java heap on the [default benchmark machine](../README.md).

![Closing replay and trade-peak comparison](itch-close-peaks.png)

**How to read the chart.** The most updates arrived at 16:00:02. The largest instantaneous pending count occurred earlier, at 15:59:50, and cleared within that second. The volume and backlog peaks measure different things. A second can carry more updates overall and still give the book worker time to absorb them between bursts.

## Full-book replay

The runner applied **804,092,639** book updates from the archive head to seed **4,852,931** visible orders and **1,640,747** price levels. Warm-up, bounded decoding and starting-book validation took **275.386 s** before the replay clock started. The timed phase consumed the staged events at their original offsets with one book worker. Each update changes the per-symbol order index and bid or ask price levels. The regular and auction trade reports contribute to the raw input accounting. Only the explicit order messages change visible book depth.

| 1× outcome | Measured result |
| --- | ---: |
| Visible-book updates applied | 19,001,281 |
| Instruments with book updates | 12,094 raw, 12,073 production |
| Lag p50 / p95 / p99 / p99.9 | 0.471 µs / 3.879 µs / 77.507 µs / 6.510 ms |
| Maximum due-to-apply lag | 42.434 ms |
| Peak pending updates during any second | 11,417 at 15:59:50 |
| Updates applied after their source second | 41 |
| Largest backlog at any second boundary | 9 |
| Backlog at the end of five minutes | 0 |
| Measured 1× wall time | 300.002 s |
| Drain after the five-minute deadline | 0.000 ms |

Lag is measured from an update's scheduled arrival to the completion of its order-book mutation, including any pacing or JVM pauses along that path. Backlog is scheduled arrivals minus completed updates, measured against the source clock. A frame arriving near the end of a second can cross the deadline with a sub-millisecond lag.

The raw frame, trade-print and book-update counts match the full-archive scan for every second. At the end the runner independently grouped the remaining order-index entries by side and price and checked them against the maintained levels of **12,094** books. It finished with 325,958 visible orders and 157,545 aggregated price levels.

## Comparison with the 15:50 trade peak

Both windows use all symbols in the same archive and the 1× exchange clock. The earlier run decoded gzip during the timed phase and aggregated trade and book-message counts. The close run decoded the bounded tape before timing and applied order-index and price-level changes during the timed phase.

| Metric | 15:50:00 trade peak | 16:00:02 book-update peak |
| --- | ---: | ---: |
| Raw frames in the five-minute window | 15,269,465 | 21,527,111 |
| Raw trade prints in the selected peak second | 48,242 | 309 |
| Book-update messages in the selected peak second | 576,451 | 1,752,467 |
| Maximum due-to-completion lag across the window | 8.202 ms | 42.434 ms |
| Book application during the replay | — | 19,001,281 mutations |

At 16:00:02, **1,752,467** book updates finished during that clock second, **1** were still pending at its end and the P99 for the source updates in that second was **6.457 µs**. Its instantaneous maximum backlog was 149 updates. The window-wide backlog peak of 11,417 cleared within the 15:59:50 second. That second carried 3.04× the book-message count at 15:50:00. The two latency figures describe their respective processing paths.

- [Run instructions and ITCH frame layout](../../docs/nasdaq-itch-file.md)
- [Close summary including comparison](book-summary.json)
- [Close replay for all 300 seconds](book-seconds.csv)
- [15:50 trade-peak report](../nasdaq-itch-day/README.md)
