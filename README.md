# Market Replay Lab

Profile historical market load and turn observable live trades into repeatable matching checks. This repository runs its Nasdaq pipeline without any trading application dependency. The optional Java matching adapter connects to an engine supplied by the caller.

## Send historical Nasdaq orders into MatchingEngine

Use `ItchShadow` to feed visible Nasdaq orders into the Java matching core and compare its observed maker selections. See the [run instructions](docs/itch-shadow.md) and the [measured results](results/itch-shadow/README.md).

## Local ITCH workbench

Select an archive in your downloads, reconstruct the Nasdaq book and run the local Java trading acceptance from one browser tab. [Start the workbench](docs/itch-workbench.md).

## Nasdaq opening replay

Reconstruct AAPL's visible Nasdaq book and opening auction from the historical ITCH file. The offline dashboard plots auction shares, continuous shares and book updates at one-second resolution. See the [run instructions and measured results](results/nasdaq-opening/README.md).

## Full-day ITCH and peak replay

Start with the [binary file walkthrough](docs/nasdaq-itch-file.md). The all-symbol benchmark streams the complete archive and replays the busiest five-minute window at 1×. See the [M5 results and peak chart](results/nasdaq-itch-day/README.md).

## Current path · one-stock Nasdaq acceptance

The acceptance runner exports a five-second AAPL window, rechecks the visible order life cycle and drives a fresh local `java-trading-system` instance. See [the data-source audit and acceptance limits](market-replay.md). The 1,000-stock opening profile and Coinbase capture farther down are separate measurements.

### Windows PowerShell

Use JDK 21 on PATH, Python 3.9+ and two local checkouts. Start in the parent directory of `market-replay-lab` and `java-trading-system`.

```powershell
$Engine = (Resolve-Path .\java-trading-system).Path
$Lab = (Resolve-Path .\market-replay-lab).Path

Push-Location $Engine
.\gradlew.bat clean check :app:bootJar
if ($LASTEXITCODE -ne 0) { throw 'java-trading-system build or tests failed' }
$Jar = (Get-ChildItem .\app\build\libs\*-SNAPSHOT.jar |
  Where-Object { $_.Name -notlike '*-plain.jar' } | Select-Object -First 1).FullName
Pop-Location

Set-Location $Lab
New-Item -ItemType Directory -Force .build, data | Out-Null
javac -d .build src/ItchHistory.java src/ItchPeak.java src/ItchWindow.java src/ItchDay.java src/ItchBookReplay.java src/ItchTradeExport.java src/ItchTradeShards.java
if ($LASTEXITCODE -ne 0) { throw 'market-replay-lab Java build failed' }
$env:JAVA_TRADING_BOOT_JAR = $Jar
py -3 -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw 'market-replay-lab tests failed' }

$Url = 'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/07302019.NASDAQ_ITCH50.gz'
$Raw = Join-Path $Lab 'data\07302019-prefix-256m.gz'
$Fetched = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss'Z'")
curl.exe --fail --location --retry 2 --range 0-268435455 --dump-header "$Raw.headers" --output $Raw $Url
if ($LASTEXITCODE -ne 0 -or (Get-Item $Raw).Length -ne 268435456 -or
    -not (Select-String -Path "$Raw.headers" -Pattern 'Content-Range:\s+bytes 0-268435455/3662140094')) {
  throw 'Expected an exact byte-zero prefix of the official Nasdaq archive'
}

py -3 .\src\stock_acceptance.py --raw $Raw --source-url $Url --fetched-at $Fetched `
  --archive-bytes 3662140094 --requested-date 2019-07-30 --symbol AAPL `
  --start 09:31:00 --end 09:31:05 --speed 1 --scenarios 8 `
  --classes .build --engine-repo $Engine --boot-jar $Jar --output .\data\aapl-1x
if ($LASTEXITCODE -ne 0) { throw 'Stock acceptance failed. Inspect data\aapl-1x\report.json' }
```

A fresh output directory contains `manifest.json`, `opening.tsv`, `events.jsonl`, `depth.json`, `trades.csv`, `report.json` and the local application's journal. Change `--speed 1` to `--speed 4` and use another output directory for an accelerated repeat. A successful process exit requires A and B to pass. It can still report C as `INSUFFICIENT_OBSERVABILITY`. The B report gives the maximum observed delay of the small, serial scenario sample. An invalid Java info response is retained alongside the report for diagnosis. The stock path uses only the Python standard library. Charting and the older Coinbase recorder use `requirements.txt`.

The test suite uses `JAVA_TRADING_BOOT_JAR` to run a fixed synthetic B scenario through a fresh local HTTP app and reopen the same journal. Without the variable this one integration test is skipped. Tests for malformed responses do not require the app. The B fixture is separate from the official ITCH experiment.

### Fixed HTTP load

Use a separate output directory to measure the actual order HTTP endpoint with a fixed synthetic place workload. The default sends 120 requests per second for 10 seconds, alternating crossing buys and sells. The report records successful acknowledgements, queue samples, outcomes, confirmation delay and same-journal restart checks. Repeat with the same rate, duration, machine and journal strategy for comparisons.

```powershell
py -3 .\src\stock_http_load.py --engine-repo $Engine --boot-jar $Jar `
  --rate 120 --seconds 10 --output .\data\http-120rps
```

## Alpaca IEX trade and quote tape

Use an Alpaca Paper account with the IEX feed. Supply `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY` through the local environment. Keep raw market data and credentials outside version control.

```powershell
py -3 .\src\alpaca_iex.py --symbol AAPL --date 2026-12-08 --start 09:30 --end 09:35 `
  --raw-dir .\data\alpaca-aapl-raw --output .\data\alpaca-aapl-replay
```

Omit `--start` and `--end` for the default 09:30–16:00 Eastern window. Select the actual closing time for early-close sessions. The downloader requests only stock trade and quote endpoints, preserves raw pages and aligns events by nanosecond timestamp. The result is an ordered local market-event tape and source report. IEX quote sizes retain the source lot unit. The tape contains trades and top-of-book quotes and supports feed and load-shape testing. Exchange order IDs and depth are unavailable through these endpoints. The ITCH runner above remains the integration test for `java-trading-system`.

An incomplete run records the failed route, time slice, response file and error. Rerun the same command with `--resume` and the original directories to verify and reuse completed raw slices from an `INCOMPLETE` report. Missing, failed or corrupted slices are downloaded from their start. The normalized tape is published only when both routes pass.

## Recorded runs

See the [M5 full-session export postmortem](results/nasdaq-itch-export/README.md) for the parallel trade exporter, timing sweep and output checksums.

See [local validation runs](results/local-validation/README.md) for the fixed HTTP baseline, Nasdaq AAPL acceptance, IEX offline rebuild, and Binance archive and peak measurements.

### Nasdaq historical opening peak

The July 30, 2019 scan covers 09:25:00 to 10:00:00 ET. The official Nasdaq TotalView-ITCH sample provided 3,975 production common stocks, excluding ETPs, with a positive reported trading volume in this window. The run selected the 1,000 largest by reported shares, with ties resolved by symbol. It is a volume-ranked cohort from one venue.

| Metric | Observed |
| --- | ---: |
| Reported shares across the 35-minute window | 89,859,223 |
| Positive reported executions or crosses | 614,297 |
| Visible book updates across the window | 12,730,045 |
| Reported shares in the peak second at 09:30:00 ET | 11,465,923 |
| Auction cross shares in that second | 11,133,705 |
| Active cohort symbols and visible book updates in that second | 1,000 and 75,925 |

The peak replay warmed its in-memory books from file start, then used the original nanosecond offsets for the one-second window. On an Apple M5 with 16 GB of RAM and Java 21, the recorded run offered 75,925 updates and applied 75,924 by the deadline. The remaining update completed 0.026 ms after the deadline. P99 from the planned arrival to book application was 0.364 ms. The replay validated order-index and price-level totals after the drain. This path measures order-index and depth application in a single process. Matching, account checks, HTTP, journal I/O and cross execution each require a different target.

Rows count disseminated gross share volume from E, printable C, P and Q messages. Q is also shown separately so a large auction print is distinguishable from a burst of book updates. Nonprintable C is still a book event. Broken-trade notifications within the window are reported separately. No such notifications were observed for the selected cohort within the recorded window. The file was read from the beginning and both passes reached 10:00 ET. These numbers describe the observed 35-minute window.

See [peak chart](results/historical/nasdaq-peaks.png), [per-second data](results/historical/activity.csv), [symbol volume](results/historical/symbols.csv) and [timed replay](results/historical/peak-replay.csv).

### Coinbase live BTC-USD

On December 9, 2026, a 90-second public matches capture returned 1,172 trades. A public REST Level 3 snapshot contained 102,136 orders. The optional target used the matching engine at revision `ec68922`.

Of the live prints, 83 could be compared against a supported isolated case seeded from a maker order in that snapshot. The engine reproduced the reported price, side and size for 76 cases. All seven comparisons that differed were price differences. The matching size in each case is an input to the synthetic IOC. The maker price comes from the independently retrieved snapshot and the reported execution price is held out from the target. For the seven discrepancies, the live price differs from the maker's captured snapshot price. Source evidence from this run cannot tell what changed between the snapshot and execution.

The public matches channel provides execution reports. In this session a separate attempt to subscribe to the full order stream without credentials returned an authentication requirement. The live comparison therefore covers snapshot-backed, single-maker execution cases. It provides neither a continuously synchronized book nor a venue-wide correctness verdict. The report shows every excluded category. No orders were sent to the venue.

See [live summary](results/live/summary.json) and [per-trade comparisons](results/live/comparisons.csv).

## Reproduce

Use Java 21 and Python 3.9 or later. Keep source archives and raw live captures outside version control.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
mkdir -p .build
javac -d .build src/ItchHistory.java src/ItchPeak.java src/ItchWindow.java src/ItchDay.java src/ItchBookReplay.java src/ItchTradeExport.java src/ItchTradeShards.java
python3 -m unittest discover -s tests -v
```

Download `07302019.NASDAQ_ITCH50.gz` from the [Nasdaq archive](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/). Use [the ITCH specification](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification_5.0.pdf) for the message layouts.

```sh
java -Xmx1g -cp .build ItchHistory "$ITCH_ARCHIVE" results/historical 09:25:00 10:00:00 1000 1000
.venv/bin/python src/plot_activity.py results/historical --session 2019-07-30
java -Xmx2g -cp .build ItchPeak "$ITCH_ARCHIVE" results/historical/symbols.csv \
  09:30:00 1000 results/historical/peak-replay.csv
```

The history command takes start time, exclusive end time, cohort size and bucket width in milliseconds. The peak command takes a cohort CSV, start time and window length in milliseconds. It tracks scheduled arrivals, application completions and deadline backlog separately.

For live data, see the Coinbase Exchange [matches channel](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels#matches-channel) and [order book endpoint](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-book). The capture contains a starting snapshot, source sequence and timestamps, local receipt timestamps and the trade records. Capture into a fresh file.

```sh
.venv/bin/python src/coinbase_capture.py live-btc.jsonl --seconds 90
javac -cp "$ENGINE_JAR" -d .build src/JavaMatchingTarget.java
.venv/bin/python src/coinbase_verify.py live-btc.jsonl results/live \
  --engine-revision "$ENGINE_REVISION" --target java -cp ".build:$ENGINE_JAR" JavaMatchingTarget
```

The verifier accepts any executable that reads the same tab-delimited standard input and generates one result per input. Inputs are trade case ID, maker side, maker price in cents, remaining snapshot-backed size in satoshis and synthetic taker size in satoshis. Output is case ID, maker side, fill price and fill size, or case ID and an explicit unsupported or no-fill result. The command exits unsuccessfully if it finds a discrepancy or has no comparable cases. This makes a discrepancy visible to a caller while retaining the full report.
