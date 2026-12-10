# 500-stock opening replay on Apple M5

The December 10, 2026 run replayed the December 9 regular-session open from 09:30 through 09:35 Eastern Time at 1×. The historical SIP tape contained 1,087,998 reported trades across 500 Nasdaq-listed symbols. The run used an Apple M5 with 16 GB RAM, Temurin 21.0.2, and a 3 GiB Java heap.

Each timestamp scheduled two synthetic Java commands for that symbol, one fixed-price, one-unit maker order and one IOC taker. Eight writers owned the 500 books and their individual GROUP journals. Group size was capped at 256 source scenarios per book. The flush target was 50 ms. The measured path started at scheduled dispatch and ended when the journal group finished flushing. The driver called TradingCore in process.

| Measurement | Result |
| --- | ---: |
| Source events | 1,087,998 |
| Accepted / rejected | 1,086,951 / 1,047 |
| Synthetic commands executed | 2,173,902 |
| Completed within the five-minute window | 1,086,808 |
| Time to flush the last 143 accepted scenarios after the window ended | 84.010 ms |
| Dispatch lag P99 | 0.818 ms |
| Scheduled arrival to durable completion P99 | 9.120 s |
| Maximum source-time backlog | 60,111 |
| Reconciliation differences | 0 |

The busiest second was 09:30:02 ET. All 50,370 scenarios from that second were accepted, and 5,068 completed their journal flush within the second. Its last scenario flushed 8.658 seconds after the second ended. The queue rejected 632 scenarios scheduled in the fourth second after the open and 415 in the fifth. This configuration missed a same-second durability and zero-rejection acceptance target.

[Run report](report.json) · [Environment and input hashes](environment.json) · [Per-second benchmark counters](per-second.csv)

![Admitted scenarios, durable completions and backlog](arrival-and-backlog.png)

## Reproduce

Build the `engine-core` JAR from [java-trading-system at 722649f](https://github.com/seriouslynot/java-trading-system/commit/722649f) using Java 21. With authorized access, capture the historical window locally with [nasdaq_batch.py](../../src/nasdaq_batch.py), using the Nasdaq listing snapshot, feed SIP, date 2026-12-09, 500 symbols, and five minutes. The original archive and schedule SHA-256 digests are in the environment record.

```sh
python3 src/prepare_nasdaq_timing.py --tape "$CAPTURE/events.jsonl.gz" \
  --report "$CAPTURE/report.json" --cohort "$CAPTURE/cohort.json" \
  --output "$RUN/schedule.tsv" --metadata "$RUN/schedule-metadata.json"
mkdir -p "$RUN/classes"
javac -cp "$CORE_JAR" -d "$RUN/classes" src/NasdaqTimedReplay.java
java -Xms512m -Xmx3g -cp "$RUN/classes:$CORE_JAR" NasdaqTimedReplay \
  "$RUN/schedule.tsv" "$RUN/new-journals" "$RUN/report"
```

The published CSV and plot contain benchmark counters. For the plot, run `python3 results/nasdaq-500-m5-1x/plot.py results/nasdaq-500-m5-1x` with Matplotlib installed.
