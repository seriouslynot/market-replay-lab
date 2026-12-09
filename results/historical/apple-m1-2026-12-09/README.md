# Apple M1 replay, December 9, 2026

The replay lab ran at `7cebef8ee22a53c54b0bafcf8cd058c98d24a320` on Apple M1 with 8 GB RAM, macOS 15.7.5, Temurin 21.0.2+13-LTS, and Python 3.14.4. All six unit tests passed.

## Nasdaq opening second

Both hosts applied the 1,000-symbol visible book stream at the source timestamps for 09:30:00–09:30:01 ET on July 30, 2019. Each trial had 75,925 planned updates, 75,924 applied by the deadline, one completed just after the deadline, and passing book invariants.

| Metric across three trials | Apple M1, 8 GB | Apple M5, 16 GB |
| --- | ---: | ---: |
| Scheduled arrival to application P99, median | 2.732 ms | 0.366 ms |
| Scheduled arrival to application P99, range | 0.055–2.757 ms | 0.364–0.435 ms |
| Scheduled arrival to offer P99, median | 2.409 ms | 0.150 ms |
| Drain after deadline, range | 0.029–0.043 ms | 0.026–0.040 ms |

The M1 median application P99 was 7.46 times the recorded M5 value. The M1 results varied across trials, with most of the measured difference appearing before enqueue. The fixed arrival schedule measures how each host handles the same burst and leaves maximum replay capacity unmeasured. [Apple M1 trial CSV](peak-replay.csv) · [Apple M5 trial CSV](../peak-replay.csv)

The M1 run used a byte-zero 256 MiB prefix of the official gzip archive, checked against the HTTP content range and the common archive ETag across segments. SHA-256 was `88f632e699cfc5971f5439a566ea67b3b76d117794b7167812569b44f51d8fba`.

From the repository root, run with JDK 21 and the verified prefix at `$ITCH_PREFIX`:

```sh
mkdir -p .build
javac -d .build src/ItchHistory.java src/ItchPeak.java src/ItchWindow.java
python3 -m unittest discover -s tests -v
for trial in 1 2 3; do
  java -Xmx2g -cp .build ItchPeak "$ITCH_PREFIX" results/historical/symbols.csv \
    09:30:00 1000 ".build/peak-$trial.csv"
done
```

## AAPL acceptance

The five-second window at 09:31 ET used `java-trading-system` revision `a8cf834b35047cc1f771d87a7342c91be9c3b483`. For each speed, all 471 normalized events and all eight synthetic trading scenarios passed. Forced restart recovered the same journal, and reconciliation reported zero anomalies. The 106 reported trades lacked sufficient source inputs for a comparable execution replay.

| Replay speed | Scenarios passed | Slowest scheduled start to final cancel acknowledgement |
| --- | ---: | ---: |
| 1× | 8 / 8 | 121.119 ms |
| 4× | 8 / 8 | 118.377 ms |

The timing includes serial scenario setup and checks over localhost HTTP. The archived summaries include counts and per-scenario timing. [Reproduction command](../../../README.md#current-path--one-stock-nasdaq-acceptance) · [1× summary](aapl-1x-summary.json) · [4× summary](aapl-4x-summary.json) · [1× manifest](aapl-1x-manifest.json) · [4× manifest](aapl-4x-manifest.json)
