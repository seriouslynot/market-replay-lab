# Reusing text journal encoding buffers

On the December 10, 2025 Nasdaq window from 14:33 to 14:43 ET, the new encoder produced **byte-identical journals** and processed **13.63% more updates per second**. The eight worker threads allocated **46.14% fewer bytes** during the measured interval. Each variant ran once, baseline first. Treat the time difference as one observation on this machine.

| Timed measurement | Baseline | Reused buffers | Change |
| --- | ---: | ---: | ---: |
| Elapsed through the final force | 120.40 s | 105.95 s | −12.00% |
| Book updates per second | 515,645 | 585,939 | +13.63% |
| CPU time across the JVM | 552.52 s | 459.73 s | −16.79% |
| GC collection time | 27.00 s | 18.30 s | −32.22% |
| Cumulative worker allocation | 145.00 GB | 78.10 GB | −46.14% |
| Worker bytes per book update | 2,335.69 | 1,258.04 | −46.14% |
| Peak process footprint including setup | 9.18 GiB | 9.15 GiB | −0.32% |
| Mean journal force | 5.00 ms | 5.07 ms | +1.48% |

## What changed

[Engine change and compatibility tests](https://github.com/seriouslynot/java-trading-system/commit/33e546e4f01cdaa93aed92d3bc9b239f60df12da) · [Benchmark runner](../../src/benchmark_codec.py) · [Recovery checker](../../src/audit_codec.py)

Java Trading System's JournalCodec now appends primitive fields and trades directly to a per-thread builder. It checks ASCII records in reusable 512-byte chunks and uses standard UTF-8 conversion for non-ASCII text. Each call returns an immutable string. The worker drops its reusable encoder if the builder grows beyond 4,096 characters. This bounds persistent scratch memory after a large sweep.

Java Flight Recorder attributed 47.19% of baseline worker allocation weight to four encoder methods in the top twelve. The new top twelve include one encoder method at 11.28%. Thread allocation counters independently measured the drop in total churn. Both peak footprints remained near 9.2 GiB. The same 10,000 forces and unchanged byte count leave storage cost largely unchanged. GC, reader waits and disk activity overlap so their individual changes cannot be added into a time saving.

## What was verified

Both JVMs used the [same original stock assignment](../itch-worker-trials/routes.csv), eight workers, 16 journal streams, no shared batches, an 8,192-record force limit, G1 and a 9 GiB heap cap. They loaded the same 3,829,308 visible orders and warmed on 1,652,215 updates before starting the timer. Each run processed 62,081,195 timed book updates, passed all 814,190 comparable maker checks, produced 3,256,784 postings and wrote 81,864,081 timed journal rows. The [window measurement scope](../itch-worker-trials/README.md) still applies, including synthetic accounts, held-out maker price, excluded auctions and 22 uncomparable ending books.

All 16 file pairs passed cmp and matched the previously audited SHA-256 digests. The optimized build read all 87,862,239 baseline records including seeding, warm-up and final validation, checking CRC and sequence continuity. It re-executed 1,262,067 IWM records in a fresh trading core. This sample covers recovery of one symbol. The local benchmark outputs were removed after verification. Neither the Nasdaq archive nor the earlier full-day journals were changed.

[Measurements](metrics.csv) · [Recovery audit](recovery.json) · [Original report](before.json) · [Optimized report](after.json) · [Original allocation profile](before-allocations.csv) · [Optimized allocation profile](after-allocations.csv) · [Baseline process stats](before.time) · [Candidate process stats](after.time) · [Reproduce](reproduce.md)
