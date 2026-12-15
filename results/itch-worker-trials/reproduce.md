# Reproduce the three-window routing trial

The fixed case uses Nasdaq TotalView-ITCH for 2025-12-10, the existing Java core at revision [7364782](https://github.com/seriouslynot/java-trading-system/commit/73647822e61fd1d2471322aa521c3e968109b06c) and the [recorded owner table](routes.csv). All 12,114 directory entries are included. Run one JVM at a time. Keep the laptop awake and the lid open. Record power mode and repeat with different execution orders before relying on a ranking.

## Prepare once

From the lab root on macOS, use Bash, JDK 21, Python 3.9 or later and rapidgzip 0.16.2. Build the matching core with `./gradlew :engine-core:jar` in the companion repository. The original run used Temurin 21.0.2, G1, 3 GiB initial heap and a 9 GiB limit. A full first pass needs about 42 GiB of working disk plus the source archive.

```bash
set -eo pipefail
P="$PWD/data/worker-windows"
JAR="$PWD/../java-trading-system/engine-core/build/libs/engine-core.jar"
ARC="$HOME/Downloads/S121025-v50.txt.gz"
mkdir -p "$P/classes"
cp results/itch-worker-trials/routes.csv "$P/routes.csv"
shasum -a 256 "$ARC" > "$P/source.sha256"
grep -q '^5a64714a79df1b5ea987b66e12d70005beeefe1cf6cea8c151d1adc842275741 ' "$P/source.sha256"
javac -encoding UTF-8 -cp "$JAR" -d "$P/classes" \
  src/{ItchHistory,ItchTradeExport,ItchTradeShards,ItchWindowCache,ItchShadow,ItchBatchPool,ItchWorkerTrial,ItchJournalAudit}.java
rapidgzip -d -c --verify -P 6 -- "$ARC" | java -Xmx2g -cp "$P/classes" ItchWindowCache "$P/cache"
cmp "$P/cache/index.csv" results/itch-worker-trials/seeds.csv
```

The extractor checks session boundaries, monotone source time, live references, remaining quantities, total frame count and zero live orders at EOF. It persists one pre-window snapshot per interval with directory entries, trading states, sides, prices, reference IDs and remaining shares. Synthetic A frames represent the live orders only in the seed. The next 630 seconds are the original framed messages with their starting ordinal in the index. These files are required to start each test without decoding the preceding hours.

Each fresh JVM populates books in reference priority order, initializes simulated maker and taker accounts, applies 30 seconds of unpaced input, drains the queues and forces the journals. This warm-up exercises matching, settlement, logging and compilation. It does not guarantee complete JIT stabilization. No earlier cash movements, order IDs or deduplication history are recovered from the previous hours. The measured interval begins after this barrier and includes reading frames, dispatch, updates, IOC probes, settlement, journal encoding, forcing, any worker transfers and the final drain. Closing book checks, journal read-back and initial archive decompression are outside the interval.

## Run the nine trials

```bash
trial() {
  local run="$P/$1-$3"
  /usr/bin/time -l java -Xms3g -Xmx9g -XX:+UseG1GC -Xlog:gc:file="$run.gc" \
    -cp "$P/classes:$JAR" ItchWorkerTrial "$P/cache" "$P/routes.csv" "$run" "$2" "$3" 2>"$run.time"
}
trial open   0 ORIGINAL
trial open   0 STATIC
trial open   0 RESERVE
trial middle 1 STATIC
trial middle 1 RESERVE
trial middle 1 ORIGINAL
trial close  2 RESERVE
trial close  2 ORIGINAL
trial close  2 STATIC
python3 src/check_worker_trials.py "$P" "$P/classes:$JAR"
```

The order rotates by window. Each worker recycles four batches of 4,096 messages. All three variants use sixteen independent journal streams to isolate placement. Eight fixed groups retain their existing owners. Eight individual stocks have their own logical groups with one writer at any time. Each journal forces at 8,192 records, with partial flushes at stage boundaries and before transferring the mobile groups. This differs from the earlier eight-file day run. The original policy here refers to the stock assignment.

| Policy | Assignment |
| --- | --- |
| ORIGINAL | Eight workers using the funded-day owners |
| STATIC | Eight workers, with COIN, IVV, IWM, META, MU, PYPL, QQQM and SMCI reassigned before the timed section |
| RESERVE | Eight original workers plus a prestarted ninth worker. It takes all eight mobile groups during scheduled exchange-time intervals, then returns them. |

The reserve intervals are [09:30, 09:35), [14:34, 14:42) and [15:58, 16:04) in New York time. At each transition, the dispatcher drains all worker queues and forces the eight mobile journals. The receiving thread gets the same book, balances, sequence, match history and journal objects through queue publication. A worker cannot mutate a transferred group until the former owner has reached the barrier. This tests scheduled transfers within one JVM. The system does not infer triggers from queue depth or perform cross-machine failover.

## Verify and retry

The checker compares each window's update total to the previously published [per-second scan](../itch-shadow-day/source-seconds.csv). It requires positive comparison coverage, equal command counts, successful ending checks for comparable books, matching posting counts and identical SHA-256 digests across all 16 journal files per window. It audits one copy of each identical stream for CRC, sequence and restart balances and replays IWM commands through a fresh core. Journal hashes include seed, lead-in and final validation writes. Timed counters exclude those stages.

The original middle and close measurements were interrupted by host sleep. To reproduce the retry path using verified reports and common inputs, run the following from the same shell. The temporary retry journals are checked against the original digests. Only their reports and digest evidence persist. The summary rejects retry clock differences of two seconds or more between external and monotonic process timers.

```bash
python3 src/retry_worker_trials.py "$P" "$P/classes:$JAR" "$P/retry" middle close
mkdir "$P/summary"
python3 src/summarize_worker_trials.py "$P" "$P/summary"
ENGINE_JAR="$JAR" python3 -m unittest discover -s tests -p 'test_worker_trials.py'
ENGINE_JAR="$JAR" python3 -m unittest discover -s tests -p 'test_shadow.py'
```

The initial checker also writes a standalone metrics.csv for a clean run without retries. Use separate output directories for independent runs. Leave the input slices and per-order journals local.
