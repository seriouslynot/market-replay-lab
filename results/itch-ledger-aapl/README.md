# AAPL from Nasdaq ITCH to the ledger and journal

This run drove the December 10, 2025 Nasdaq TotalView-ITCH window **09:40:00 through 09:40:05 ET** into `java-trading-system`'s funded `TradingCore` and `FileJournal`. `market-replay-lab` reconstructed the opening book from the archive prefix and checked **22 of 22 eligible displayed executions**. The 1,185 source book updates produced **1,691 local commands**, including the inferred IOC probes. Thirteen hidden prints were counted separately. Seven live orders in the opening book were outside engine limits. [Input and coverage](manifest.json) · [Replay instructions](../../docs/itch-ledger-replay.md)

The trial deposited cash and shares into two synthetic accounts. The initial balances conservatively cover every planned reservation, including the opening orders and the IOC caps. The initial journal held 39,158 records, including two deposits. Each timed run recovered a copy of that same seed journal. The archive scan, approximately 0.31 s of seed recovery per invocation, and the final reconciliation are outside the timed loop. [Command plan and funding digests](manifest.json)

## What disk cost

Three runs per policy used the same unpaced suffix on the [default benchmark machine](../README.md). The table gives medians across the three runs. Both policies added 101,526 bytes and produced byte-identical completed journals.

| Measurement | Force every command | Group commit, up to 64 commands |
| --- | ---: | ---: |
| Commands applied | 1,691 | 1,691 |
| Timed processing | 6,714.07 ms | 120.55 ms |
| Time inside file force calls | 6,431.95 ms | 91.09 ms |
| Force calls | 1,691 | 27 |
| Force call P99 | 4.11 ms | 3.96 ms |
| Commit batch P99 | 4.47 ms | 15.57 ms |

Group commit processed the measured suffix **55.7× as fast**. A force call still cost about 4 ms at P99. The gain came from sharing 27 force calls across the same 1,691 records. Force calls accounted for about 96% of the every-command runtime. The group P99 covers processing and forcing all commands in a batch, so it grows even as total processing time falls. The unpaced driver measures execution through durable completion. Queue dwell and market-time acknowledgement latency require paced requests. [All six timings](comparison.json)

## What recovered

Both fault runs targeted the group containing the first inferred IOC fill at sequence **39,167**. The runner halted the JVM with exit code 77 at each commit boundary and resumed in a fresh JVM.

| Fault point | Prefix recovered | Commands applied after recovery |
| --- | ---: | ---: |
| Group buffered, before write and force | 39,158 | 1,691 |
| Force completed, before success returned | 39,222 | 1,627 |

Both completed journals matched the uninterrupted journal byte for byte. The ending book and account balances matched, including frozen cash and inventory. The **96 postings** comprise eight funding postings and 88 settlement postings. Both recovered posting streams matched the same digest. A separate zero-balance trial denied one source-priced buy for insufficient cash and one source-priced sell for insufficient inventory. Both denials survived restart with an empty book and zero balances. The automated fixture also checks recovery from an incomplete final journal record. These tests exercise process restart under the measured storage configuration. [Recovery and risk evidence](comparison.json) · [Before-force marker](fault-before.txt) · [After-force marker](fault-after.txt)

[Replay implementation](https://github.com/seriouslynot/market-replay-lab/commit/f088685e1fd05016b11fe98d396d1bcc8d8f73c9) · [Trading engine build](https://github.com/seriouslynot/java-trading-system/commit/9d2e710b41e40c7d2f733b900d5875eae1cdbffb)
