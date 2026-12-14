# Nasdaq ITCH Full Day and Timed Peak

The benchmark streamed the official [December 10, 2025 Nasdaq TotalView-ITCH sample](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/) from local storage. The source was 11,557,662,295 compressed bytes, with SHA-256 `5a64714a79df1b5ea987b66e12d70005beeefe1cf6cea8c151d1adc842275741`. [Benchmark environment and measurement guide](../README.md)

![Market-session peaks with one hour before open and after close, plus five-minute replay](itch-day-peaks.png)

**How to read the chart.** The left column shows three distinct peaks. More trades were printed at 15:50, the auction dominated the share-volume spike at 16:00, and the book-update peak came at 16:00:02. The right column zooms into the five-minute trade-count peak. Its lag is for the aggregation step. For the cost of mutating order-book state near the close, see the [separate closing replay](../nasdaq-itch-close/README.md).

| Measurement | Observed result |
| --- | ---: |
| Directory instruments | 12,114 locates |
| Instruments with trade prints | 10,638 raw, 10,635 production |
| Common and ordinary shares with prints | 5,286 production instruments, excluding ETPs |
| Full-archive source frames | 846,781,990 |
| Full-day production trade prints | 23,599,369 |
| Full-day production published shares | 2,622,224,439 |
| Raw book-update messages | 833,317,160 |
| Untimed scans | 72.528 s and 72.857 s |
| Fastest observed average | 11.68 million source frames/s |

The original scan and the independently repeated full decode agreed on all 86,400 by-second raw counts. The second decode used the directory's `Authenticity` field and identified three test instruments that contributed 729 prints across the day. The timed run processed every frame in the window, including test traffic. The published production counts were then checked against the corrected directory and per-second totals.

## Five minutes at original speed

The highest production trade-print count was **48,242** in the second starting **15:50:00 Eastern**. The timed run covered 15:47:30 through 15:52:30 Eastern, with the end excluded.

| Measurement | Observed result |
| --- | ---: |
| Source frames processed | 15,269,465 |
| Production instruments with prints | 6,663 |
| Production trade prints | 757,067 |
| Raw book-update messages | 14,853,954 |
| 1× clock elapsed | 300.0001 s |
| Largest frame-to-aggregation lag | 8.202 ms |
| Frames completed after the end of their source second | 20 |
| Trade prints completed after the end of their source second | 0 |
| Matching counts against the full scan | 300 of 300 seconds |

Preparing the timed stream took another 65.122 s to read from the start of the gzip archive to the selected window. That preparation is outside the 1× clock.

The highest share-volume second was 16:00:00, with 531,376,079 raw shares, including 530,799,984 auction shares. The most book-update messages occurred at 16:00:02, with 1,752,467 messages in one second. The completed 1× measurement targets the trade-print peak.

The processing path reads and decompresses the archive, decodes all ITCH frames, counts trade prints and book-update messages, and updates per-second and per-symbol aggregates. The timed run checks sustained processing of that specific input. Visible-depth reconstruction and trade execution have their own verification paths.

- [Binary layout and reproduction commands](../../docs/nasdaq-itch-file.md)
- [Full-scan summary](day-summary.json)
- [Timed-window summary](peak-summary.json)
- [All 300 measured seconds](peak-seconds.csv)
- [Full-book replay at the 16:00:02 close peak](../nasdaq-itch-close/README.md)
