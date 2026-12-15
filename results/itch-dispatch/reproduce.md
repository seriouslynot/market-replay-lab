# Compare shared and fixed dispatch buffers

Follow [the window preparation steps](../itch-worker-trials/reproduce.md#prepare-once) to set up the three cached slices. Reuse the saved inputs for subsequent runs. This experiment reads the middle window and checks its cache digests before launching either JVM. It uses the local engine JAR built at the same revision. From the lab root in Bash on macOS with JDK 21 run the following with a new output directory.

```bash
P="$PWD/data/worker-windows"
JAR="$PWD/../java-trading-system/engine-core/build/libs/engine-core.jar"
OUT="$P/dispatch"
javac -cp "$JAR" -d "$P/classes" src/{ItchHistory,ItchTradeExport,ItchTradeShards,ItchShadow,ItchWindowCache,ItchWorkerTrial,ItchBatchPool,ItchAllocationSummary}.java
python3 src/benchmark_dispatch.py "$P/cache" "$P/classes:$JAR" "$OUT" middle
for policy in fixed shared; do
  java -cp "$P/classes" ItchAllocationSummary "$OUT/$policy/allocation.jfr" > "$OUT/$policy/allocations.csv"
done
ENGINE_JAR="$JAR" python3 -m unittest discover -s tests -p 'test_shadow.py'
ENGINE_JAR="$JAR" python3 -m unittest discover -s tests -p 'test_worker_trials.py'
```

The interval is [14:33, 14:43) in New York time. The program runs fixed first, then shared. Each fresh JVM restores the same 3,829,308 visible orders and applies the preceding 30 seconds of market input before timing starts. The two runs share the original symbol assignment, terminal history threshold of 256, 8,192-record force policy, sixteen logical journal streams, eight matching threads and a 9 GiB heap limit. The assignment is held constant from the historical replay. The pool learns no symbol weights and requires no knowledge of future events.

The runner checks the input counts, all trade comparison counters, ending checks, posting counts and all sixteen journal hashes against the audited [trial evidence](../itch-worker-trials/evidence.json). Each temporary journal set is discarded when its run finishes. Reports, Java Flight Recorder profiles and timing logs remain in the output directory. The check rejects process clock differences of two seconds or more. Raw profiles are local.

The measured interval includes slice reading, dispatch, matching, synthetic balances, settlement, journal writes and final drain. The tail starts after the last input frame and ends after all worker queues and partial writes have been flushed. Worker input wait measures time in ready-queue takes returning a data block. It omits fence messages and includes possible scheduling and GC delays. Worker waits overlap. Buffer stalls measure failed immediate acquisitions that lead to waiting for returned capacity. JFR allocation weights describe sampled allocation volume on matching threads. They do not measure retained heap or CPU time saved by any proposed change.
