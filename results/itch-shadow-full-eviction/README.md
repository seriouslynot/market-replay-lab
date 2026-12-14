# Full-speed replay after terminal-cache eviction

The redesigned terminal-cache path processed the entire December 10, 2025 Nasdaq ITCH session in **37 min 24.29 s**, versus **50 min 36.06 s** for the published baseline, or **26.1% less wall time**. Both runs sent the same order flow through the Java matching core. The pacing clock was disabled for both.

The runs use the [default benchmark machine](../README.md), Temurin 21.0.2, G1 with an 8 GiB heap limit, rapidgzip 0.16.2 with six workers, eight matching workers, and the same symbol weights and terminal threshold. The baseline on December 11 and rerun on December 14 are individual runs on the same host. The new run samples resources every ten seconds. [Full-session baseline](../itch-shadow-day/README.md) · [Independent 1× experiment](../itch-shadow-cache-eviction/README.md)

| Measure | Before | After |
| --- | ---: | ---: |
| Replay wall time | 50 min 36.06 s | 37 min 24.29 s |
| Source book updates per second | 274,473 | 371,305 |
| Engine book rebuilds | 189,490 | 245 |
| Cache-triggered book rebuilds | 189,245 | 0 |
| Java place calls | 805,348,333 | 519,422,081 |
| Local price-level priority repairs | 987 | 2,709 |
| Reader waiting for worker buffers | 43 min 48.85 s | 32 min 6.84 s |
| Share of wall time waiting for worker buffers | 86.6% | 85.9% |
| Java CPU time | 230 min 31.85 s | 180 min 26.86 s |
| Mean busy cores, Java and decoder | 4.64 / 10 | 4.93 / 10 |
| Peak process footprint, Darwin time | 8.33 GiB | 8.36 GiB |
| Highest sampled Java used heap | 7.73 GiB | 7.82 GiB |

**Correctness agreed.** Both runs consumed **846,781,990** source frames, the same **833,317,160** order-book updates and **12,114** directory entries. The two runs and the independent audit agree for every source second. All **15,953,991** eligible maker comparisons passed, with zero mismatches, and all **12,114** ending books matched. The archive SHA-256 was checked again. The timed path spans archive decoding, Java matching and the ending book check. Funded account and journal validation have a [separate design](https://github.com/seriouslynot/java-trading-system/blob/main/docs/itch-ledger-journal-plan.md).

![Offline replay progress, sampled CPU and memory](resources-and-throughput.png)

**How to read the chart.** The upper panel uses elapsed wall time. A steeper line advances through more source frames per second. At 160 million frames the baseline took 271.84 s and the revised run took 298.39 s. At 800 million frames those measurements were 2556.51 and 2081.50 s. The revised run moves ahead around 22 minutes. Java CPU use rises around the same part of the run, while decoder CPU remains low at most sample points. In the bottom panel, the heap repeatedly reaches its limit and drops during collection. The process-tree RSS line has a different sampling and accounting method.

The revised run evicted terminal history **189,250** times without rebuilding those books. It still rebuilt books on other state transitions. Local price-level priority repairs increased, while Java place calls fell with the removal of bulk book reinsertion. The worker routing and bounded batch pools stayed the same. When a worker runs out of reusable batches, the reader waits for it and temporarily stops dispatching to the other workers. Reader wait time and the CPU plot show how uneven processing limits total utilization. [Matching engine change](https://github.com/seriouslynot/java-trading-system/commit/43f99ea44fd916f7f25cbece5afa67b209e0a291) · [Replay code](https://github.com/seriouslynot/market-replay-lab/commit/5a9fa03e1d0b43f71807fed1a3d6e431a1cbfe4a)

## Resource use

- **CPU.** The revised run sampled a peak of **6.92 core equivalents** across Java and its decoder. The table's mean is total user and system CPU time divided by wall time. CPU samples are macOS process-reported values.
- **Memory.** The revised process tree's highest sampled RSS sum was **4.55 GiB**. The table separately shows Darwin's reported peak footprint and the application's sampled JVM heap use. The RSS sum is sampled physical resident memory and can count shared pages more than once. System-wide compressor and swap samples are in the CSV.
- **GC.** The revised JVM logged **1,665 pauses**, totaling **718.25 s**, with **49 full collections** and a maximum pause of **16.76 s**. GC pauses can overlap time when the reader is waiting for a worker. The historical full-speed evidence contains wall time and process CPU without a GC trace. The matching [1× experiment](../itch-shadow-cache-eviction/README.md) provides the separately scoped before-and-after GC comparison.

## What arrived at the close

The second beginning at **16:00:02 ET** contained **1,752,467** book updates, of which **1,714,266** were `D` deletions and **278** were `X` partial cancellations, or **97.84%** combined. A `D` message removes the remaining displayed order. The message's stock locate, tracking number, timestamp and reference identify the change. The feed does not provide the reason for the deletion. Every recorded order change stayed in the run. [Closing message audit](close-types.csv) · [Nasdaq ITCH definitions](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification.pdf)

## Reproduce the measurements

Follow the [full-day instructions](../../docs/itch-shadow-day.md) to build the Java classes and generate the weight file. From the repository root, use the macOS resource sampler to launch the same command and add a GC trace.

```sh
python3 results/itch-shadow-full-eviction/profile-macos.py data/full-run.log data/full-resources.csv \
  java -Ditch.shadow.adaptiveCache=true -Ditch.shadow.weightFile=data/day-profile/day-symbols.csv \
  -Xms3g -Xmx8g -XX:+UseG1GC -Xlog:gc:file=data/full-gc.log -cp ".build:$ENGINE_JAR" \
  ItchShadowDay "$ITCH_ARCHIVE" data/full-day-itch 43f99ea 8 2000 rapidgzip 6
```

The [close audit](CloseTypeAudit.java) counts source frame types by second. Build it with `javac -cp .build -d .build results/itch-shadow-full-eviction/CloseTypeAudit.java`. Run it with `java -cp .build CloseTypeAudit "$ITCH_ARCHIVE" rapidgzip 15:59:45 16:00:10 data/close-types.csv`. The [plot script](plot.py) reads the results in this directory and the baseline directory with Matplotlib.

- [Comparison and resource summary](comparison.json) · [Optimized run report](report.json)
- [CPU and memory samples](resources.csv) · [GC log](gc.log) · [Wall-clock run log](run.log)
- [Identical source updates by second](../itch-shadow-day/source-seconds.csv) · [Run instructions](../../docs/itch-shadow-day.md)
