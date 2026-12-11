# Nasdaq ITCH export performance postmortem

The fastest full-session export on the Apple M5 with 16 GB RAM took **28.555 seconds**, down from **58.426 seconds** for the previous best pipeline. A repeat with the same six gzip workers and three order-state workers took **32.353 seconds**. That puts the observed improvement at **2.05× for the best run** and **1.81× for the repeat**.

Both versions decoded 846,781,990 frames from the same Nasdaq archive and wrote the same 23,600,098 published trade rows in source order. Each output was 1,506,091,857 bytes. Timing includes gzip decoding, reconstructing the order state needed to price executions, formatting CSV, writing it, forcing the file to storage and publishing it under its final name.

## What limited the earlier version

The early baseline combined sequential gzip decoding and a boxed Java order map in one thread. Using primitive order references and overlapping gzip decoding with state updates and buffered export reduced the total from 139.052 to 60.888 seconds. The later bulk frame reader brought the built-in pipeline to 58.514 seconds. The equivalent pipeline using eight rapidgzip workers took 58.426 seconds.

The Java side still used one thread to parse ITCH messages, look up and mutate order state, and format each trade. In the eight-worker gzip run, Java consumed 58.134 CPU seconds over 58.426 elapsed seconds. A separate JFR run of the built-in pipeline identified order-map lookup and deletion as the two largest Java method samples at **65.42%** and **11.79%**. These are sampling shares. The profiled run took 76.720 seconds and is tracked separately from the throughput measurements.

Removing the repeated lookup for a single order mutation reduced a built-in pipeline run from 58.514 to 58.011 seconds. That single comparison shows a smaller elapsed-time change than the end-to-end parallel export.

## What changed and why it helped

1. **Ship whole input blocks to workers.** The coordinator frames the decoded stream once and assigns stateful events to 32 logical shards by Nasdaq Stock Locate. Up to four 4 MiB blocks are in flight, with shared input bytes. Dispatch happens once per ready shard and block, keeping per-message queue and copy costs low.
2. **Parallelize the serial order work.** Independent shards share a worker pool. Each shard completes its work for the earlier block before starting its next block. Same-symbol adds, replacements, cancels and executions therefore see the correct earlier state, even when other symbols run in parallel. Workers recover the displayed price for an `E` execution and format the trade row before giving it back to the coordinator.
3. **Keep final output ordered and buffered.** The coordinator appends completed blocks in input order, writing each block in source frame order. The final file force happens before the atomic rename. The fastest run spent **5.12 ms** on that final force. The total already includes ongoing writes and the final force.

The gain comes from overlapping decompression with **several independent streams of order-state work and trade formatting**. The fastest run used **7.97 equivalent busy cores** across both processes, compared with about **2.73** for the earlier eight-worker gzip pipeline. More configured workers can leave the coordinator and output order constraints intact. Ten decoding workers and three state workers ran slower than six plus three in this sweep. The benchmark measures that difference without isolating how much came from scheduling, shared caches or other system effects.

## Full-session sweep

| Gzip workers | State workers | Wall time | Average equivalent busy cores |
| ---: | ---: | ---: | ---: |
| 2 | 4 | 56.410 s | 3.14 |
| 3 | 4 | 43.733 s | 4.38 |
| 3 | 6 | 45.747 s | 4.39 |
| 3 | 8 | 46.593 s | 4.31 |
| 4 | 4 | 40.473 s | 5.30 |
| 6 | 4 | 31.791 s | 8.08 |
| 6 | 3 | **28.555 s** | 7.97 |
| 8 | 3 | 33.358 s | 7.51 |
| 8 | 4 | 30.618 s | 8.04 |
| 10 | 3 | 31.710 s | 7.83 |
| 6 | 3 | **32.353 s, repeat** | 8.18 |

Equivalent busy cores are the Java and child process CPU seconds divided by elapsed time measured by the wrapper. The sweep used Temurin 21.0.2 on arm64, rapidgzip 0.16.2 and a 4 GiB maximum Java heap. Runs were sequential on the same machine. The two observations of the selected configuration show the run-to-run spread. These measurements select a configuration among the ones tested.

## Correctness and scope

- The source is Nasdaq TotalView-ITCH 5.0 `S121025-v50.txt.gz`, dated December 10, 2025 Eastern time. Its SHA-256 is `5a64714a79df1b5ea987b66e12d70005beeefe1cf6cea8c151d1adc842275741`.
- The complete CSV SHA-256 for every measured export is `0a15ac1b4461872f2c093bce04dc48402db77141be01167ab91174034ee2a14d`. The earlier validation also compared 618 AAPL opening prints with the independently checked opening export.
- The regression suite covers updates across shard-block boundaries, per-symbol order sequencing, result equivalence across modes, the handling of printable executions and the failure to publish a CSV after a corrupt input.
- The timing covers the historical market-data export. The live trading application's order acknowledgments, account ledger and journal synchronization are measured by its own workloads.

[Reproduction commands](../../docs/nasdaq-itch-file.md#parallel-order-state-export-on-the-m5) · [Serial measurements](serial-measurements.json) · [Sharded measurements and checksums](sharded-measurements.json)
