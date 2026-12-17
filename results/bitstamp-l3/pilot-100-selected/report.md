# Bitstamp public L3 replay | 100 minutes requested

From 2026-12-16T08:44:00+00:00 until 2026-12-17T01:53:00+00:00 exclusive, using local arrival time. 100 of 100 minutes were recorded. Transport status is DATA_GAP. The comparison verdict is MISMATCH.

The load consists of 9 separate time segments. Only the selected minutes contribute orders and trades. Other raw files can supply book warmup or recovery. The clock interval includes gaps.

The archive contains 25,407,276 published order changes and 29,722 trade messages. 269 markets had order activity. The busiest aligned second was 2026-12-16T09:18:31+00:00 with 22,323 order updates. Files total 1.531 GiB compressed, excluding snapshots and warmup.

| Build | Processed L3 | Accepted placements | Rejected placements | Same IDs / price / quantity | Engine only | Feed only on seeded books | Wall s | L3/s | Mean cores | RSS MiB | GC ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Original | 25,360,638 | 6,437,531 | 6,228,420 | 9,907 | 12,310 | 19,782 | 191.225 | 132,622 | 1.11 | 2163.5 | 5276 |
| Higher numeric limits | 25,360,638 | 12,665,251 | 700 | 26,944 | 27,775 | 2,745 | 191.780 | 132,238 | 1.18 | 1608.5 | 5355 |
| Higher limits and experimental subtypes | 25,360,638 | 12,635,124 | 15 | 29,665 | 150 | 24 | 200.059 | 126,766 | 1.15 | 1576.7 | 7029 |

The Java benchmark reads each raw gzip once per build, checks SHA-256, converts exact decimals to integer ticks and lots, dispatches per market to eight workers and compares observed fills. It excludes HTTP, account checks, journals and snapshot download. Rates include warmup overhead. A one-minute batch duration does not measure live request latency.

The original core is 52d053892cde635840e2e906acafd49843246901. The higher-limit build only changes maximum price and quantity. No account or monetary calculations use this build. The third run treats subtype 5 as post-only and zero-price subtype 2 as marketable IOC, two unverified hypotheses. Order changes and trade prints are observations. A delete cancels any live remainder. Simulated accounts by side cannot reproduce actual ownership or self-trade prevention. The report cannot certify exchange equivalence.

Markets seeded with a two-sided book numbered 266 of 276. There were 17,276 updates without a usable seed and 29,362 received updates isolated while awaiting recovery. There were 4533 snapshot reseeds. Missing source traffic cannot be counted or restored from snapshots. Independent final public snapshot checks matched on 0 of 0 comparable books. A partial run has no final snapshot. Check summary.json for exclusions and first differences.
