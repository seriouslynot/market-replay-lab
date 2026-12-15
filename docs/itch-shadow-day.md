# Replay the full ITCH session into MatchingEngine

`ItchShadowDay` opens a TotalView-ITCH 5.0 archive once and consumes its complete session. It dispatches every stock directory and supported book or trade record by stock locate. Each worker owns a collection of single-symbol matching engines and receives each symbol's records in source order. The directory includes common stocks, funds and other listed issues. The report gives the directory cardinality, per-message input counts and the number of ending books checked.

For a displayed execution `E`, the worker submits an inferred IOC and compares the actual maker reference, price, shares, side and remaining quantity. `C` changes the visible quantity and remains outside the IOC comparison. Auction `Q`, undisplayed `P`, crossed books, non-trading states and engine limit exclusions have separate counters. A semantic data gap quarantines the affected symbol for the rest of the file. Counts of input messages still include its subsequent records. The status distinguishes a data gap from a maker mismatch.

The decoder and matching workers run on the CPU. By default each worker has four private 4,096-record blocks, including any under assembly or processing. The reader waits when workers fall behind. A stock locate always routes to the same worker, so price-time state stays consistent. On reaching the terminal-order threshold, the runner clears terminal lookup records through the engine API. Live orders and price-time queues keep their state. The adaptive option gives larger books extra terminal-history room. The optional weight file uses trade counts to distribute symbols across workers. All stock locates remain eligible for processing. Reconstruction still handles a crossed source book returning to an uncrossed state.

The wall time includes decompression, dispatch, core processing and the ending book check. The report records Java CPU time, sampled heap, reader backpressure and source-time peak updates. The process runs as fast as it can consume the archive. Source updates per second describe the market clock. Replay throughput describes wall-clock processing. This run covers the matching core. Ledger, journaling, HTTP and exchange queue delay require separate measurements.

## Optional shared buffers

Set `-Ditch.shadow.sharedBatches=64` on the Java invocation to let busy workers borrow up to 64 additional blocks across the whole process. The default is zero. A free private block always goes first. A borrowed block enters the same worker FIFO. On completion the worker returns outstanding credits to the shared pool before refilling its private allocation. The reader waits if its destination has no private credits and all shared credits are in use. Workers keep exclusive ownership of their symbols.

A day-run block contains 4,096 payloads of 44 bytes and eight-byte ordinals. The additional payload arrays for 64 blocks total 13 MiB. The funded trial runner also stores a four-byte logical lane per entry, for 14 MiB. Queue references and object headers are extra. The maximum configurable count is 512. The limit applies to the whole run regardless of worker count.

Check `shared_batch_peak` against `shared_batch_capacity`. The per-worker `borrowed_batches` is cumulative, `buffer_stalls` counts waits after exhausting available credits and `reader_backpressure_ns` measures reader time waiting. A larger backlog can delay final drain. See the [controlled dispatch comparison](../results/itch-dispatch/README.md).

## Reproduce

Build the companion JAR from [engine revision `43f99ea`](https://github.com/seriouslynot/java-trading-system/commit/43f99ea44fd916f7f25cbece5afa67b209e0a291) with `./gradlew :engine-core:jar` on macOS or `.\gradlew.bat :engine-core:jar` on Windows. The day runner uses the `clearTerminalOrderHistory` API introduced in that revision. Use JDK 21. On macOS, the example assumes `rapidgzip` is already installed and available on PATH.

```sh
ENGINE_JAR=../java-trading-system/engine-core/build/libs/engine-core.jar
ITCH_ARCHIVE="$HOME/Downloads/S121025-v50.txt.gz"
mkdir -p .build data
javac -cp "$ENGINE_JAR" -d .build src/ItchHistory.java src/ItchTradeExport.java \
  src/ItchTradeShards.java src/ItchShadow.java src/ItchBatchPool.java src/ItchShadowDay.java src/ItchReplayTiming.java src/ItchDay.java
java -Xms128m -Xmx512m -cp .build ItchDay "$ITCH_ARCHIVE" data/day-profile --scan-only
/usr/bin/time -lp java -Ditch.shadow.adaptiveCache=true \
  -Ditch.shadow.weightFile=data/day-profile/day-symbols.csv \
  -Xms3g -Xmx8g -XX:+UseG1GC -cp ".build:$ENGINE_JAR" \
  ItchShadowDay "$ITCH_ARCHIVE" data/full-day-itch 43f99ea 8 2000 rapidgzip 6
```

On Windows, use the native Java decoder, PowerShell and the Windows classpath separator.

```powershell
$EngineJar = (Resolve-Path '..\java-trading-system\engine-core\build\libs\engine-core.jar').Path
$Archive = Join-Path $HOME 'Downloads\S121025-v50.txt.gz'
New-Item -ItemType Directory -Force .build, data | Out-Null
javac -cp $EngineJar -d .build src/ItchHistory.java src/ItchTradeExport.java src/ItchTradeShards.java src/ItchShadow.java src/ItchBatchPool.java src/ItchShadowDay.java src/ItchReplayTiming.java
if ($LASTEXITCODE -ne 0) { throw 'ItchShadowDay compile failed' }
java -Xms3g -Xmx8g -XX:+UseG1GC -cp ".build;$EngineJar" ItchShadowDay $Archive data/full-day-itch 43f99ea 8 2000
```

Use a fresh output directory. Set the revision argument to the actual engine build. Append an exclusive time after the decoder and thread count to preview the prefix. For a native preview, use `native 1 09:35:00` in those three argument positions. A preview can pass comparisons and will report that the complete file was not consumed.

Outputs are `report.json` and `source-seconds.csv`. The source file is a dependency of the run and stays outside Git. The weight profile is generated separately and its scan time is outside the matching run. See the [full-speed comparison](../results/itch-shadow-full-eviction/README.md) for the GC flags and macOS resource sampler used in the repeat run. Use the [Nasdaq archive](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/) to obtain it, then compare the SHA-256 digest with the [sample manifest](../results/itch-shadow/manifest.json).

## Measure a peak at 1×

Add `-Ditch.shadow.startEt=15:35:00` before the class name or classpath, and pass `16:05:00` after the decoder arguments to cover the late trade-count peak and the closing book-update peak in one 30-minute test. Use `native 1 16:05:00` for the built-in decoder. The loader reads the prefix, reconstructs live orders and seeds the engines before starting the 1× clock.

The dispatcher releases each millisecond's messages at the end of that millisecond. Each worker records completion after applying the update. The report includes the highest backlog observed at a millisecond boundary, the deadline backlog, the time to finish after the deadline, and the upper bounds of binned latency percentiles. Preparation time is a separate measurement. Use `timed-seconds.csv` to inspect and reconcile both peak seconds and the surrounding load.
