# Bitstamp public L3 replay | 37 minutes requested

From 2026-12-16T08:44:00+00:00 until 2026-12-16T09:25:00+00:00 exclusive, using local arrival time. 37 of 37 minutes were recorded. Transport status is DATA_GAP. The comparison verdict is MISMATCH.

The load consists of 3 separate time segments. Only the selected minutes contribute orders and trades. Other raw files can supply book warmup or recovery. The clock interval includes gaps.

The archive contains 10,446,735 published order changes and 14,008 trade messages. 267 markets had order activity. The busiest aligned second was 2026-12-16T09:18:31+00:00 with 22,323 order updates. Files total 0.628 GiB compressed, excluding snapshots and warmup.

| Build | Processed L3 | Accepted placements | Rejected placements | Same IDs / price / quantity | Engine only | Feed only on seeded books | Wall s | L3/s | Mean cores | RSS MiB | GC ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Original | 10,442,777 | 2,596,552 | 2,618,175 | 4,774 | 5,114 | 9,234 | 51.481 | 202,846 | 1.19 | 1065.59 | 808 |
| Higher numeric limits | 10,442,777 | 5,214,548 | 179 | 12,964 | 11,348 | 1,044 | 48.520 | 215,226 | 1.25 | 1141.69 | 624 |
| Higher limits and experimental subtypes | 10,442,777 | 5,201,223 | 8 | 13,992 | 76 | 16 | 52.716 | 198,096 | 1.24 | 1123.48 | 840 |

The Java benchmark reads each raw gzip once per build, checks SHA-256, converts exact decimals to integer ticks and lots, dispatches per market to eight workers and compares observed fills. It excludes HTTP, account checks, journals and snapshot download. Rates include warmup overhead. A one-minute batch duration does not measure live request latency.

The original core is 52d053892cde635840e2e906acafd49843246901. The higher-limit build only changes maximum price and quantity. No account or monetary calculations use this build. The third run treats subtype 5 as post-only and zero-price subtype 2 as marketable IOC, two unverified hypotheses. Order changes and trade prints are observations. A delete cancels any live remainder. Simulated accounts by side cannot reproduce actual ownership or self-trade prevention. The report cannot certify exchange equivalence.

Markets seeded with a two-sided book numbered 266 of 276. There were 3,958 updates without a usable seed and 0 received updates isolated while awaiting recovery. There were 84 snapshot reseeds. Missing source traffic cannot be counted or restored from snapshots. Independent final public snapshot checks matched on 0 of 0 comparable books. A partial run has no final snapshot. Check summary.json for exclusions and first differences.
