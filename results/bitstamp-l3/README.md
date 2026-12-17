# Bitstamp L3 | Where the Java matcher diverged

The capture stopped early on 17 December 2026. We retained **291 distinct minutes** in 11 segments, with 67,834,162 public order events and 77,733 trade messages. The longest continuous segment was 83 minutes. The 24-hour target remains incomplete. The [219-minute benchmark](bench-219/report.md) covers the earliest 219 of the 291 retained minutes. The experimental build processed 53,969,359 order events in 116.53 seconds and matched 62,015 of 62,135 observed trades. It produced 260 additional fills.

## What the runs showed

1. [Eight minutes](pilot-8/report.md) exposed a unit mismatch. A one-million-unit order cap rejected many valid orders when quantities were expressed in the smallest asset unit. We preserved the original build and raised only the price and quantity caps in a private benchmark build.
2. [Recovery after a disconnect](gap-trial.json) isolated 3,390 observed updates while waiting for replacement snapshots. All 44 affected markets recovered. The independent public book matched 263 of 263 comparable snapshots. Missing events remain unknown.
3. [37 selected minutes](pilot-37-selected/report.md) contained 10,446,735 order events and peaked at 22,323 per second. After exclusions the experimental build processed 10,442,777 events in 52.72 seconds. Of 14,008 published trades, 13,992 matched both order IDs, price and size. There were 76 extra local fills and 16 feed-only fills. The verdict remains **MISMATCH**.
4. [100-minute pilot](pilot-100-selected/report.md) used an earlier selection rule. The subsequent arrival-age audit excluded 13 of these minutes. Keep this run separate from the final inventory.
5. [Repeated load](repeated-volume.json) replayed four decoded minutes 360 times with fresh books, totaling 286,327,800 order updates. [Process timing](volume-resources.log) includes JVM startup. This tests repeated in-memory load and does not measure sustained daily throughput.

The experimental adapter treats subtype 5 as post-only and zero-price subtype 2 as marketable IOC. Both mappings are hypotheses. Trades remain independent observations. Public order notifications cannot establish hidden liquidity, ownership or every original instruction. The benchmark excludes HTTP, account admission, settlement and durable logging.

## Evidence and code

[Coverage](coverage.json) · [Minute timestamps](trial-selection.json) · [SHA-256 inventory](selected.sha256) · [Source and run instructions](../../src/bitstamp/README.md)

The inventory uses local arrival minutes, with a single intact file, orders in every second, no detected chain break or known transport fault, and a five-second arrival-age cutoff. Local clock error can affect this test. Timestamp and hash lists identify the private inputs. No raw archives or credentials are included.
