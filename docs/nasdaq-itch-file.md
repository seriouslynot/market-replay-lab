# Reading a Nasdaq TotalView ITCH File

`S121025-v50.txt.gz` is the Nasdaq Stock Market's TotalView-ITCH 5.0 sample for December 10, 2025. The Nasdaq filename convention is `SMMDDYY-v50.txt.gz`. Unzipping the file yields binary records. The parser can decompress in memory as it reads so it does not need an uncompressed copy on disk.

The archive contains activity on the **Nasdaq execution venue**. Its directory includes securities listed on Nasdaq and other exchanges that Nasdaq can trade. An all-symbol run uses every locate in this archive. The separate common and ordinary share count excludes ETPs and test issues using the directory fields. [Nasdaq sample archive](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/) · [ITCH 5.0 specification](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification.pdf)

## Read one binary frame

The uncompressed stream repeats a two-byte, unsigned big-endian length followed by that many payload bytes. The first payload byte determines the message type and the layout of the remaining bytes. Offsets here start at the first payload byte, after the length.

```text
00 0c | 53 00 00 00 00 09 e6 5b 59 a8 bf 4f | 00 27 | 52 …
  12    S  locate  track     timestamp    O      39    R
```

The first frame in the sample is a 12-byte `S/O` Start of Messages. Its exchange timestamp is 03:01:24.979730623 Eastern. The next payload has 39 bytes and type `R`, a stock-directory message.

| Payload offset | Width | Field |
| ---: | ---: | --- |
| 0 | 1 byte | ASCII message type |
| 1 | 2 bytes | Stock Locate, which identifies the instrument for that session. Global `S` uses 0. |
| 3 | 2 bytes | Nasdaq internal Tracking Number |
| 5 | 6 bytes | Nanoseconds since midnight Eastern |
| 11 onward | Varies | Fields specific to the message type |

Read numeric fields as unsigned big-endian values and text fields as ASCII. `Price(4)` uses four decimal places, so `2777500` means USD $277.75. Quantities are shares. Apply events in file order and retain the frame ordinal. A historical file does not carry the capture's receive time or transport sequence. The Tracking Number is an internal field and is not suitable for detecting gaps.

## Turn messages into three outputs

| Message | Book construction | Published volume or session state |
| --- | --- | --- |
| `R` Stock Directory | Map the daily locate to the symbol | Load issue class, authenticity and ETP flag |
| `A` / `F` Add Order | Insert the visible order using its reference, side, price and shares | One book-update message |
| `X` / `D` / `U` Cancel, Delete, Replace | Reduce shares, remove the order or replace it under a new reference | One book-update message |
| `E` Order Executed | Reduce the referenced order; look up its resting price for the execution | One book-update and one continuous print |
| `C` Executed With Price | Reduce the referenced order at its displayed price level | One book-update; its explicit execution price and shares count toward tape volume only when Printable is `Y` |
| `P` Trade | No visible-order change | One continuous print |
| `Q` Cross Trade | No visible-order change | Positive share count contributes one aggregate cross print; a zero-volume cross still marks completion |
| `B` Broken Trade | No visible-order change | Separate correction message. The day benchmark counts published gross activity and reports breaks. |
| `S` / `H` / `I` | No visible-order change | Market hours, instrument trading status and auction imbalance |

For the AAPL book, replay the earlier messages for that locate before showing the selected window. Keep a map from order reference to remaining quantity. Group visible orders by side and integer price to get the displayed quantity and order count for each level.

The recorded AAPL market-hours marker is `S/Q` at 09:30:00.000052322. Its opening cross is a separate `Q/O` at 09:30:00.048997298, price $277.75 and 380,253 shares. The preceding `I/O` is an indicative imbalance update. The bulk cross contributes once to auction volume. Non-printable executions can already be represented in that bulk print. [Measured AAPL example](../results/nasdaq-opening/README.md)

## Run the all-symbol benchmark

Use JDK 21 from the repository root and point the second command at the downloaded file. This run is independent of the local trading application.

```powershell
New-Item -ItemType Directory -Force .build, data | Out-Null
javac -d .build src/ItchHistory.java src/ItchDay.java src/ItchWindow.java src/ItchPeak.java
java -Xms128m -Xmx512m -cp .build ItchDay "$HOME/Downloads/S121025-v50.txt.gz" data/s121025-day
```

1. The untimed pass streams from gzip through the end-of-messages frame and verifies that decompression reaches the end of the file. Every valid source frame is counted. The pass reports print count, share volume and book-update-message count in separate one-second buckets. Use `--scan-only` to stop here.
2. The second pass selects the busiest second by **trade-print count** on production symbols, then processes all source frames in the 300-second window centered on that second. It reads to the start before starting the 1× clock, uses source timestamps to schedule frames and checks every second against the full scan.
3. Compare the measured 1× wall time and lag after source due time, including the number of frames and prints that crossed their original second deadline. The per-second report exposes local bursts and catches a replay that merely finishes eventually.

| Output | Use |
| --- | --- |
| `day-summary.json` | Complete archive counts, scan duration, peak locations and selected window |
| `day-seconds.csv` and `day-symbols.csv` | One row per exchange-clock second or traded instrument |
| `peak-summary.json` | Actual 1× run, lag and agreement against the full pass |
| `peak-seconds.csv` and `peak-symbols.csv` | Per-second input and deadline counts and traded instruments in the measured window |

This benchmark measures compressed read, ITCH decoding, instrument identification and the aggregation of real exchange outputs. The single-symbol opening replay additionally rebuilds visible depth. The archive exposes market events rather than every original client order, so these counts support market-data throughput conclusions. Matching, client balances, journal persistence and HTTP have separate workload tests.

## Replay the close with full visible books

Use the same archive and `day-seconds.csv` from the full-day scan. The close benchmark applies all visible-book messages from the file head to warm the order indexes and aggregated price levels. It stages the 300-second input and validates its frame, print and book-update counts against the full scan before starting the real-time clock.

```powershell
javac -d .build src/ItchHistory.java src/ItchDay.java src/ItchPeak.java src/ItchBookReplay.java
java -Xms1g -Xmx5g -cp .build ItchBookReplay "$HOME/Downloads/S121025-v50.txt.gz" 15:57:32 16:02:32 data/s121025-day/day-seconds.csv data/s121025-close
```

`book-seconds.csv` compares due and applied updates. Backlog counts all source updates due by that point whose book mutation has yet to finish. Lag runs from the 1× source due time until the book mutation completes. The worker applies updates in file order. `book-summary.json` includes the window deadline and final order-index and price-level checks. [Measured close replay and comparison](../results/nasdaq-itch-close/README.md)

## Export the full session's published trades

The trade export walks the full gzip archive and writes a CSV in source frame order. It retains the frame ordinal, exchange timestamp, stock locate, symbol, match number, fixed-point price, quantity and cross type. The order-reference state supplies the displayed price for `E` executions. The published tape uses only printable `C` executions and positive-volume crosses. A broken trade gets a separate row keyed by match number. The raw gzip remains the input for replaying administrative and order messages.

```powershell
javac -d .build src/ItchHistory.java src/ItchTradeExport.java src/ItchTradeShards.java
java -Xms1g -Xmx4g -cp .build ItchTradeExport "$HOME/Downloads/S121025-v50.txt.gz" data/s121025-trades pipeline
```

`pipeline` runs gzip decompression on one producer thread, maintains packed price and quantity in per-symbol primitive order maps, and writes CSV through a buffered file channel. Memory use is bounded by the current order state and small byte buffers. The reader checks through the archive's End of Messages and gzip EOF. The writer flushes and calls `FileChannel.force(true)` before atomically renaming `trades.csv.part` to `trades.csv`. A failed run leaves a partial file in that run directory.

Use `reference` to compare sequential decoding and boxed order maps. The optional `rapidgzip <executable> <threads>` mode checks the external decoder's exit status and enables gzip CRC verification before publication. Timing covers the export and reports the final forced flush separately. [Java FileChannel documentation](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/nio/channels/FileChannel.html) · [rapidgzip](https://github.com/mxmlnkn/rapidgzip)

### M5 full-session measurements

The December 10, 2025 sample produced 23,600,098 published trade rows and 1,506,091,857 CSV bytes. All five exports matched the same CSV SHA-256. The output was also checked against 618 published rows from the separately verified AAPL opening window.

| Profile | End-to-end wall time | Final force |
| --- | ---: | ---: |
| Sequential gzip and boxed order map | 139.052 s | 6.886 ms |
| Java pipeline and primitive order maps | 60.888 s | 6.001 ms |
| Eight-thread rapidgzip and buffered framing | 67.532 s | 6.734 ms |
| Java pipeline and bulk framing | 58.514 s | 6.783 ms |
| Eight-thread rapidgzip and bulk framing | 58.426 s | 6.868 ms |

These are single-run comparisons on the same M5 and input. The final force measurement covers the forced flush at the end. The complete wall time includes reading the compressed archive, decoding, maintaining per-order state, formatting the trades and writing the file. In these profiles the Java order-state and CSV formatting stages run on one thread.

### Parallel order-state export on the M5

The sharded mode processes 32 logical shards keyed by Stock Locate. A shared pool can take work from any ready shard. Across blocks, a shard processes its earlier frames before its later frames. The coordinator keeps up to four 4 MiB input blocks in flight, writes each block in source order, and waits for gzip validation and the file force before publishing the CSV. Primitive order updates look up an existing order once for each mutation.

With `rapidgzip` on PATH from the repository root:

```sh
mkdir -p .build data
javac -d .build src/ItchHistory.java src/ItchTradeExport.java src/ItchTradeShards.java
java -Xms1g -Xmx4g -cp .build ItchTradeExport \
  "$HOME/Downloads/S121025-v50.txt.gz" data/s121025-sharded \
  shardedRapidgzip rapidgzip 6 3
```

The final arguments select the gzip and order-state worker counts. The built-in gzip variant takes `sharded 4`. These modes write the same CSV in source frame order, including interleaved trades from different shards.

The fastest observed profile on the Apple M5 used `rapidgzip 0.16.2`, six decompression threads, three order-state workers and a 4 GiB maximum Java heap. Its 28.555 s export and 32.353 s retest produced the same 1,506,091,857-byte CSV as the serial export. CPU time divided by wrapper wall time measured 7.97 and 8.18 busy-core equivalents for the two runs respectively.

| Decode threads | Order workers | Full-session wall time |
| ---: | ---: | ---: |
| 3 | 4 | 43.733 s |
| 4 | 4 | 40.473 s |
| 6 | 4 | 31.791 s |
| 8 | 4 | 30.618 s |
| 6 | 3 | **28.555 s**, 32.353 s retest |
| 10 | 3 | 31.710 s |

All tested full-session outputs matched SHA-256 `0a15ac1b4461872f2c093bce04dc48402db77141be01167ab91174034ee2a14d`. That check covers all 23,600,098 published rows, in the exact source order, with the file-force time included in wall time.
