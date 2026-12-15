# Does a reserve worker help at the peak?

**Keep the original eight-worker assignment as the default for these three windows.** Its timed intervals add up to 298.46 seconds, compared with 342.00 for static reassignment and 327.89 for a scheduled ninth worker. The extra worker helped during the sustained afternoon burst. Extending that result to the open or close would have slowed this run.

The comparison uses 12,114 Nasdaq directory symbols on December 10, 2025. Each entry below gives timed seconds and book updates per second. All three policies run at full speed through the Java trading core, synthetic funding, reservations, settlement and durable journal writes.

| New York time | Original 8 | Reassigned 8 | Scheduled 8 + 1 |
| --- | ---: | ---: | ---: |
| 09:30–09:40 | **36.08 s · 880,295/s** | 49.01 s · 648,136/s | 78.81 s · 403,050/s |
| 14:33–14:43 | 142.34 s · 436,147/s | 177.80 s · 349,162/s | **118.71 s · 522,961/s** |
| 15:55–16:05 | 120.04 s · 251,829/s | **115.19 s · 262,418/s** | 130.38 s · 231,859/s |

![Window throughput and elapsed time](trials.png)

## What changed

**Open.** With static reassignment the dispatcher waited 1.72 seconds for W7 buffers, down from 26.66. Its W3 wait rose from 4.18 to 33.84 seconds. With the reserve active for the first five minutes, throughput fell 54.21% from the original. Both handoffs together took 0.29 seconds. The measured costs extend beyond the handoff itself.

**Afternoon.** The selected window contains the busy minute beginning at 14:35:28. Sending the eight selected symbols to W8 from 14:34 to 14:42 lifted throughput by **19.90%** and saved 23.63 seconds. W7 wait fell from 135.16 to 41.18 seconds while the sum across all workers fell from 135.76 to 110.65 seconds. Process CPU use rose from 5.05 to 5.51 cores on average. This is the strongest candidate for a repeated scheduling test.

**Close.** The 16:00:02 deletion burst falls inside the window. Static placement improved throughput by 4.20%. A reserve from 15:58 to 16:04 reduced throughput by 7.93%. The reserve lowered W0 wait from 33.2 to 13.0 seconds, but W2 wait increased from 6.8 to 24.7 seconds and W6 from 41.0 to 47.1 seconds. The two transfers cost 0.83 seconds. A lower predicted peak in journal rows alone did not guarantee faster processing. CPU, GC and force times varied across trials. Reader wait includes time blocked while other work proceeds. These timings overlap and cannot be added to reconstruct elapsed time.

## Warm-up and measurement

A single archive extraction took 58.99 seconds. The [three snapshots](seeds.csv) and 630-second slices occupy 4.38 GiB combined. Each fresh JVM restored the visible book from 30 seconds before the start, seeded synthetic balances and processed those 30 seconds at full speed. Snapshot order counts were 871,271, 3,829,308 and 4,215,869. Preparation took 1.79–1.89, 10.49–11.43 and 8.53–9.55 seconds respectively. Peak process footprint ranged from 9.15 to 9.30 GiB. The protocol limits repeated decoding and storage. It does not establish a minimum sufficient JIT warm-up.

The opening trials completed without the long clock interruptions observed subsequently. During the first afternoon and closing series, macOS recorded repeated sleep and wake events. The external process times for those six trials ranged from 1,744 to 9,269 seconds. They are preserved as interrupted evidence. We repeated those six trials from the same cached inputs. Each retry's external and monotonic process clocks agreed within 0.1 seconds. The headline table uses the initial open and all six retries. The timed section excludes JVM startup, initial book recovery, warm-up, final book checks and offline audit. See [all metrics](metrics.csv) and [both sets of raw reports and hashes](evidence.json).

## Correctness and limits

Across the three distinct intervals, each policy applied 124,072,536 updates and matched 2,749,674 out of 2,749,674 comparable visible E executions. Direction and quantity of the incoming IOC are inferred. The adapter checks maker, price, size, side and remaining quantity. It used 98,092 price-override C messages for visible book maintenance. Auctions, hidden trades and those C messages are excluded from the IOC comparison. Ending checks covered 12,086, 12,092 and 12,100 books, with 28, 22 and 14 uncomparable books. The test accounts start from the same synthetic funding convention at each snapshot.

All 16 logical journal streams agreed byte for byte across policies within each window, including the retries. One copy per window passed CRC and sequence checks, with full IWM recovery through a fresh core. Twelve automated tests passed, including partial fills on both sides of an ownership transfer and an incomplete input tail. The trial journals were removed after hash verification. The source archive, earlier full-day journals, [cached input hashes](cache-sha256.txt) and measured reports were retained.

The eight mobile stocks were selected using this same day's load profile. This is an in-sample test with one uninterrupted observation per combination. A 4.20% difference warrants replication before changing the default. No original-speed backlog, P99 arrival lag, dynamic trigger or distributed failover result follows from this experiment. The next test should train on prior sessions, rotate execution order over repeated runs and measure per-symbol CPU and buffer stalls before choosing which symbols to hand off.

[Commands and timing boundaries](reproduce.md) · [Worker implementation](../../src/ItchWorkerTrial.java) · [Snapshot builder](../../src/ItchWindowCache.java) · [Routing table](routes.csv)
