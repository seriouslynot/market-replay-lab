# Nasdaq AAPL Opening Replay

The replay follows AAPL on the Nasdaq Stock Market from 09:24:59 to 09:30:05 Eastern time on December 10, 2025. It reconstructs the venue's visible book from the start of the archive and retains system hours, security status, opening imbalance and opening cross messages. The historical runner produces an offline HTML page. The `MarketSource` protocol is the integration point for a future live adapter.

- [Nasdaq sample directory](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/)
- [TotalView-ITCH 5.0 specification](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification.pdf)
- [Measured replay report](s121025-aapl-report.json)
- [Independent raw-frame checkpoints](s121025-aapl-reference.txt)

## Observed opening

The source is `S121025-v50.txt.gz`, 11,557,662,295 compressed bytes. The local SHA-256 is `5a64714a79df1b5ea987b66e12d70005beeefe1cf6cea8c151d1adc842275741`. The parser checked the archive prefix through the exclusive window boundary. The digest identifies the input file used for this run.

| Feed message | Time in New York | Source observation |
| --- | --- | --- |
| Last AAPL opening NOII | 09:29:59.036861206 | $277.75 reference price, 380,253 shares paired and zero imbalance |
| Start of market hours | 09:30:00.000052322 | Frame 27,730,433 |
| AAPL opening cross | 09:30:00.048997298 | **$277.75, 380,253 shares**, frame 27,762,294, match 417307 |

| One-second metric | 09:30:00 ET | Largest second in this window | Window total |
| --- | ---: | ---: | ---: |
| Auction volume | 380,253 shares | 380,253 shares at 09:30:00 | 380,253 shares |
| Continuous volume | 9,099 shares | 9,099 shares at 09:30:00 | 34,220 shares |
| Visible book updates | 1,245 events | 4,866 events at 09:30:03 | 11,426 events |

At the cross, the visible best bid was 78 shares at $277.75 and the best ask was 20 shares at $277.85. The cross report supplies aggregate price and volume. The order messages drive depth. A non-printable `C` execution still reduces the resting order and contributes zero to published volume. A zero-volume cross supplies a completion signal and contributes zero shares.

## Verification

The replay scanned 29,544,891 frames, carried 4,808 AAPL resting orders into the window and emitted 11,758 records. A separate state reducer checked 11,619 book and trade records with zero mismatches. The other 139 records were 138 opening NOII updates and one market-hours marker. The individual security's trading status came from the warm-up.

The reference program reads the raw archive independently of the production exporter. The two paths agreed on five bid and ask levels at the start, at the cross and at the end, including order counts. They also agreed on the last opening NOII, the market-hours marker, the opening cross, all three metrics for the opening second, window totals and peak buckets.

This run verifies historic market-data reconstruction. All 618 observed execution or trade events lack sufficient inputs for exact exchange matching reproduction. The replay keeps the exchange outputs traceable by file ordinal and match number.

## Reproduce

From the repository root with JDK 21 and Python 3.9 or newer, set the input path to the downloaded official file.

```powershell
New-Item -ItemType Directory -Force .build | Out-Null
javac -d .build src/ItchHistory.java src/ItchWindow.java src/ItchPeak.java src/ItchDay.java src/ItchBookReplay.java src/ItchTradeExport.java src/ItchTradeShards.java
py -3 src/opening_replay.py --raw "$HOME/Downloads/S121025-v50.txt.gz" --archive-bytes 11557662295 --output data/aapl-opening
java tests/OpeningArchiveReference.java "$HOME/Downloads/S121025-v50.txt.gz"
py -3 -m unittest discover -s tests -v
```

Open `data/aapl-opening/opening-replay.html` locally. It starts at the recorded opening cross. Use the time slider, the premarket reset, playback speed and the chart extent to inspect the session. The generated directory also stores the archive manifest, session state, normalized events, trades and the JSON validation report.
