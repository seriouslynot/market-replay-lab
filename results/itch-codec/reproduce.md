# Compare two text encoders

Use JDK 21 on macOS and the [existing input cache](../itch-worker-trials/reproduce.md#prepare-once). Start with a clean directory for build and output. The raw journal pairs require about 12.6 GiB of temporary space. The engine repository must have the old revision locally. The working tree must contain the candidate codec.

```bash
set -eo pipefail
P="$PWD/data/worker-windows"
C=$(mktemp -d "$P/codec.XXXXXXXX")
ENGINE="$PWD/../java-trading-system"
BASE=73647822e61fd1d2471322aa521c3e968109b06c
mkdir "$C/base-src" "$C/baseline" "$C/optimized" "$C/classes"
git -C "$ENGINE" archive "$BASE" engine-core/src/main/java | tar -xf - -C "$C/base-src"
javac --release 21 -encoding UTF-8 -d "$C/baseline" $(find "$C/base-src/engine-core/src/main/java" -name '*.java')
javac --release 21 -encoding UTF-8 -d "$C/optimized" $(find "$ENGINE/engine-core/src/main/java" -name '*.java')
javac -cp "$C/baseline" -d "$C/classes" src/{ItchHistory,ItchTradeExport,ItchTradeShards,ItchShadow,ItchWindowCache,ItchWorkerTrial,ItchBatchPool,ItchAllocationSummary,ItchJournalAudit}.java
python3 src/benchmark_codec.py "$C" "$P/cache" "$C/classes" "$C/baseline" before
python3 src/benchmark_codec.py "$C" "$P/cache" "$C/classes" "$C/optimized" after
python3 src/audit_codec.py "$C" "$C/classes:$C/optimized"
```

Compare compiled engine trees before interpreting results. Only JournalCodec and its nested encoder differed in this experiment. Both runs use the same replay classes. The runner requires the historical source totals, fixed route hash, 16 original journal hashes and the same timed counts and durability policy. The second run calls cmp for each pair of files. The audit reads the old output with the new classes, checks record CRCs, continuity and deposits, and recovers IWM in a fresh funded core. The runner leaves raw journals under the two run directories until the comparison and audit have finished. Keep raw data and JFR files local.

The timed interval starts after book restoration, warm-up and JFR initialization. It ends after draining queues and forcing the final batch. Worker allocation volume is the difference between two JVM thread allocation counter readings for the eight matching threads. CPU seconds and GC collection time are process metrics. Allocation profiles use JFR ObjectAllocationSample events with stack traces, aggregated by the nearest application frame. Their weights are estimates. Process peak footprint comes from macOS time -l.
