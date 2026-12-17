# Bitstamp public L3 replay | 219 selected minutes

**DATA_GAP · MISMATCH**. The experimental adapter matched 62,015 of 62,135 published trades by market, both order IDs, price and quantity. It also produced 260 additional fills. Of the 120 published trades without a match, 42 were feed-only, 77 fell inside recovery intervals and one lacked a usable book.

This run used the earliest 219 distinct minutes in the retained inventory, measured by local arrival time from 2026-12-16 08:44 UTC to 2026-12-17 04:25 UTC, end exclusive. Each build replayed the selection once.

The load consists of 11 separate time segments. Only the selected minutes contribute orders and trades. Other raw files can supply book warmup or recovery. The clock interval includes gaps.

The archive contains 54,090,382 published order changes and 62,135 trade messages. 269 markets had order activity. The busiest aligned second was 2026-12-16T09:18:31+00:00 with 22,323 order updates. Files total 3.288 GiB compressed, excluding snapshots and warmup.

| Build | Processed L3 | Accepted placements | Rejected placements | Same IDs / price / quantity | Engine only | Feed only on seeded books | Wall s | L3/s | Mean cores | RSS MiB | GC ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Original | 53,969,359 | 13,686,736 | 13,269,319 | 19,466 | 26,021 | 42,591 | 118.972 | 453,632 | 1.29 | 1952.75 | 2702 |
| Higher numeric limits | 53,969,359 | 26,954,625 | 1,430 | 56,705 | 53,282 | 5,352 | 121.291 | 444,959 | 1.32 | 2163.97 | 2619 |
| Higher limits and experimental subtypes | 53,969,359 | 26,897,052 | 30 | 62,015 | 260 | 42 | 116.531 | 463,131 | 1.31 | 1935.19 | 2539 |

Reading, decompressing, hashing, parsing and converting the input took 111.44 of the experimental run’s 116.53 seconds. The measured rate includes that work and warmup. The largest change between the builds was fill agreement. Raising the numeric caps alone left 53,282 engine-only fills, compared with 260 under the experimental order-type assumptions.

The Java benchmark reads each raw gzip once per build, checks SHA-256, converts exact decimals to integer ticks and lots, dispatches per market to eight workers and compares observed fills. It excludes HTTP, account checks, journals and snapshot download. Rates include warmup overhead. A one-minute batch duration does not measure live request latency.

The original core is 52d053892cde635840e2e906acafd49843246901. The higher-limit build only changes maximum price and quantity. No account or monetary calculations use this build. The third run treats subtype 5 as post-only and zero-price subtype 2 as marketable IOC, two unverified hypotheses. Order changes and trade prints are observations. A delete cancels any live remainder. Simulated accounts by side cannot reproduce actual ownership or self-trade prevention. The report cannot certify exchange equivalence.

Markets seeded with a two-sided book numbered 266 of 276. There were 45,536 updates without a usable seed and 75,484 received updates isolated while awaiting recovery. There were 5242 snapshot reseeds. Missing source traffic cannot be counted or restored from snapshots. Three further order records remain outside those categories in the selected minutes. The decoder recorded four unsupported values across the wider input including warmup. No independent closing snapshot was available for this partial run.

[Detailed results](summary.json) · [Per-second order counts](seconds.csv) · [Selected minutes](selection.json) · [Input hashes](input.sha256) · [Replay code](../../../src/bitstamp/README.md)

Process resource measurements are available for the [original](stock.time), [higher-limit](wide.time) and [experimental](probe.time) runs. Raw payloads are omitted.
