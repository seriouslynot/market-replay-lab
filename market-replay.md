# Historical market validation

The fixtures answer two questions. Can market-data processing reproduce the observable book? Does the Java core match, reserve, release and recover correctly when given explicit orders at market-derived prices and quantities?

## Inputs and commands

Python 3 is sufficient for the market-data checks. Keep the input files in a local data directory. The validator operates on the original archives and does not submit orders.

```sh
python3 scripts/market-replay.py lobster \
  data/LOBSTER_SampleFile_MSFT_2012-06-21_10.zip \
  data/LOBSTER_SampleFile_AAPL_2012-06-21_10.zip

python3 scripts/market-replay.py hyperliquid \
  --updates data/hl-incremental_book_L2-2024-12-01.csv.gz \
  --snapshots data/hl-book_snapshot_5-2024-12-01.csv.gz \
  --trades data/hl-trades-2024-12-01.csv.gz

./gradlew :engine-core:test --tests '*MarketDerivedScenariosTest'
```

- **Nasdaq** uses the LOBSTER MSFT, AAPL, AMZN, GOOG and INTC ten-level samples for June 21, 2012. For each supported event, the validator computes the expected size change at the affected price and compares it with the two adjacent published snapshots when both quantities can be established. The first row supplies the opening baseline. Hidden executions and levels outside observable depth are counted separately. [Sample files](https://php.lobsterdata.com/info/DataSamples.php) · [Event and snapshot semantics](https://php.lobsterdata.com/info/DataStructure.php)
- **Hyperliquid** uses Tardis data for the BTC perpetual on December 1, 2024. The validator reconstructs the L2 book from event groups and compares the top five levels against the vendor's separately published snapshots for the same feed. It also validates trade IDs and positive price/size fields. [L2 updates](https://datasets.tardis.dev/v1/hyperliquid/incremental_book_L2/2024/12/01/BTC.csv.gz) · [Five-level snapshots](https://datasets.tardis.dev/v1/hyperliquid/book_snapshot_5/2024/12/01/BTC.csv.gz) · [Trades](https://datasets.tardis.dev/v1/hyperliquid/trades/2024/12/01/BTC.csv.gz)

Market comparisons fail with a nonzero exit status on a discrepancy and report the first affected row or timestamp. The Java tests use synthetic orders and account balances at observed market prices and sizes. They verify FIFO, partial execution followed by cancellation, exact value, postings, and recovery, including fractional BTC using integer units.

## Local results

The shared core and the in-process submission service passed 134 JUnit cases, including the market-derived cases and both cancellation admission configurations. An in-process API drill used two JVMs with the same local journal. The writer was killed after 64 acknowledgments and the new process recovered all 64 orders. Same-ID retries created no new orders and reconciliation found no differences. The HTTP crash drill requires a runtime that can bind a local port.

In a short 512-worker in-process benchmark with a two-second warmup and four-second measurement, group commit at up to 256 commands per batch completed 55,988 commands/s at a P99 of 20.638 ms. The 1,024-command limit completed 56,360 commands/s at a P99 of 19.859 ms. These single runs include business rejections and bypass HTTP, throttling and bounded admission. Compare repeated measurements and per-operation rejection and latency before changing defaults.

| Data | Input rows | Comparable checks | Differences |
| --- | ---: | ---: | ---: |
| Nasdaq MSFT | 668,765 | 665,148 affected-price transitions | 0 |
| Nasdaq AAPL | 400,391 | 389,058 affected-price transitions | 0 |
| Nasdaq AMZN | 269,748 | 267,303 affected-price transitions | 0 |
| Nasdaq GOOG | 147,916 | 144,002 affected-price transitions | 0 |
| Nasdaq INTC | 624,040 | 620,480 affected-price transitions | 0 |
| Hyperliquid BTC perpetual | 6,018,000 price-level rows | 135,977 five-level snapshots | 0 |

The Nasdaq totals are 2,110,860 source rows and 2,085,991 comparable transitions. Five initial rows and 24,864 subsequent hidden executions are counted separately. The Hyperliquid replay processed 150,450 book messages. The remaining 14,473 produced no change in the top five. The trade file contained 42,301 records and no duplicate trade IDs.

These checks cover visible market-data behavior. The public samples supply market outputs and partial state. The Java test scenarios supply their own order instructions and balances. Perpetual margin and live exchange shadow matching remain separate validation targets.

## Clocked single-host load test

Export the same time window for all local LOBSTER ZIP files and run one durable Java core per symbol in a shared JVM. Use a new trace directory and new journal directory for each run.

```sh
python3 scripts/market-replay.py timeline data/LOBSTER_SampleFile_*_2012-06-21_10.zip \
  --start-seconds 34200 --duration-seconds 900 --output data/replay/open-15m

./gradlew :engine-core:historicalLoadBench -Ptraces="$PWD/data/replay/open-15m" \
  -Pjournals="$PWD/data/replay/open-15m-30x" -Pspeed=30
```

The exporter keeps row order within each symbol and anchors offsets to the same session time. Live-visible adds and cancels supply order events. Visible execution prints drive synthetic IOC orders because the incoming instructions are absent. Events whose order IDs precede the selected window may be skipped. The load test reports skipped events and business rejections alongside processed attempts.

Each book waits for its scheduled event times and groups commits by batch size or a flush interval. Durable latency is measured from the planned arrival to the completion of local journal synchronization. The report includes per-book P99, remaining time lag at the final event, journal size, a sampled peak JVM heap, and reconciliation differences. The latency includes local scheduling and persistence. Network, HTTP, and `EngineService` admission queues are measured separately.

### First Apple M5 baseline

These runs used an Apple M5 with 16 GB RAM and a 10-core CPU, Java 21 with a 2 GiB maximum heap, a 256-command group maximum and a 2 ms target flush interval. Open the same historical window for each profile. The 20-book case deliberately runs four copies of each of the five real symbol traces on the same clock.

| Real symbols / books | Historical window | Replay speed | Wall time | Events offered / applied | Worst per-book durable P99 | Largest end lag | Sampled peak JVM heap | Journal size | Reconciliation differences |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 / 5 | 1 min | 1× | 59.993 s | 12,876 / 12,757 | 27.915 ms | 9.552 ms | 35.0 MiB | 0.66 MB | 0 |
| 5 / 5 | 15 min | 30× | 30.015 s | 125,580 / 125,002 | 39.005 ms | 19.924 ms | 152.4 MiB | 6.52 MB | 0 |
| 5 / 20 | 15 min | 30× | 30.076 s | 502,320 / 500,008 | 178.213 ms | 82.867 ms | 242.0 MiB | 26.70 MB | 0 |

Applied counts include business rejections (3, 184 and 736 respectively). The one-minute run establishes a measured real-time lower bound of five books. The 30× runs assess burst pressure over a longer source interval. Longer wall-clock runs are required to establish sustained limits. Sampled JVM heap is separate from resident process memory.

The larger next input is Nasdaq's raw TotalView-ITCH archive, which supports a wider real-symbol universe. The current clocked importer accepts LOBSTER ZIP files. [Nasdaq archive](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/)
