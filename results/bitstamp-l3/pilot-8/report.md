# Bitstamp public L3 replay | 8 minutes requested

From 2026-12-16T08:44:00+00:00 until 2026-12-16T08:52:00+00:00 exclusive, using local arrival time. 8 of 8 minutes were recorded. Transport status is RECORDED_WINDOW. The comparison verdict is MISMATCH.

The archive contains 1,656,842 published order changes and 1,694 trade messages. 264 markets had order activity. The busiest aligned second was 2026-12-16T08:50:04+00:00 with 12,207 order updates. Files total 0.100 GiB compressed, excluding snapshots and warmup.

| Build | Processed L3 | Accepted placements | Rejected placements | Same IDs / price / quantity | Engine only | Feed only on seeded books | Wall s | L3/s | Mean cores | RSS MiB | GC ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Original | 1,656,075 | 407,642 | 419,610 | 544 | 756 | 1,150 | 3.520 | 470,457 | 1.61 | 720.86 | 71 |
| Higher numeric limits | 1,656,075 | 827,227 | 25 | 1,515 | 1,752 | 179 | 3.631 | 456,103 | 1.70 | 866.48 | 84 |
| Higher limits and experimental subtypes | 1,656,075 | 825,294 | 2 | 1,685 | 25 | 9 | 3.573 | 463,556 | 1.80 | 732.28 | 81 |

The Java benchmark reads each raw gzip once per build, checks SHA-256, converts exact decimals to integer ticks and lots, dispatches per market to eight workers and compares observed fills. It excludes HTTP, account checks, journals and snapshot download. Rates include warmup overhead. A one-minute batch duration does not measure live request latency.

The original core is 52d053892cde635840e2e906acafd49843246901. The higher-limit build only changes maximum price and quantity. No account or monetary calculations use this build. The third run treats subtype 5 as post-only and zero-price subtype 2 as marketable IOC, two unverified hypotheses. Order changes and trade prints are observations. A delete cancels any live remainder. Simulated accounts by side cannot reproduce actual ownership or self-trade prevention. The report cannot certify exchange equivalence.

Markets seeded with a two-sided book numbered 266 of 276. There were 767 updates without a usable seed and 0 updates after a gap. Independent final public snapshot checks matched on 0 of 0 comparable books. A partial run has no final snapshot. Check summary.json for exclusions and first differences.
