# Verify Nasdaq ITCH orders in MatchingEngine

`ItchShadow` opens a TotalView-ITCH 5.0 archive at its first frame. It prepares the visible book up to the requested start and submits supported displayed orders and changes through the `java-trading-system` `MatchingEngine` APIs. Raw quantities are whole shares and prices remain integers in USD × 10,000.

For an eligible `E` record, the adapter infers the opposite side and uses the executed share count as the IOC quantity. The IOC has a permissive limit that is independent of the observed execution price. It compares the engine's maker reference, price, quantity, side and resulting maker balance of shares with the ITCH record and the preceding displayed state. Coverage and differences apply to this maker selection experiment. The feed does not supply the original taker instruction or the full undisplayed book. [Nasdaq TotalView-ITCH 5.0 specification](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification.pdf)

- `A/F` place a visible order. `X/D` reduce or remove it. `U` cancels the old reference and places the replacement.
- `C` updates available shares. `P` and `Q` record non-displayed and auction prints. `B` is counted as a trade break. These records do not trigger IOC probes. Counts represent ITCH records, and one match reference can cover several distinct records.
- Probes exclude crossed books, a reported non-trading state, and cases where an order outside `EngineLimits` could affect the result. Final book checks cover the supported displayed orders. A crossed ending book is counted separately.
- `feed` preserves file order at the same price. `reference` orders each price by unsigned Nasdaq reference. In reference mode the adapter repairs affected price levels through the normal order APIs before the next eligible probe on that side. After a mismatch the next probe starts from the recorded book and the run still reports the mismatch.
- A missing order reference, duplicate execution record, timestamp regression or incomplete boundary produces `DATA_GAP`. The filename and upstream file ordinals do not provide a transport continuity guarantee. A bounded run stops at the first frame at or past the requested end. Hash the original input separately for repeatability.

The adapter exercises the in-process matching core. Funds, ledger, journal recovery, REST and real-time capture are outside this experiment. The workbench keeps its application-level synthetic **账本与恢复测试** as a separate mode.

## Run on Windows

From the companion `java-trading-system` checkout, run `.\gradlew.bat :engine-core:jar` using JDK 21. Run the following from the `market-replay-lab` checkout. Update the archive path and use the actual revision of the JAR build.

```powershell
$env:ENGINE_JAR = (Resolve-Path '..\java-trading-system\engine-core\build\libs\engine-core.jar').Path
$Archive = Join-Path $HOME 'Downloads\S121025-v50.txt.gz'
$EngineRevision = '2ae1ee0'
New-Item -ItemType Directory -Force .build, data | Out-Null
javac -cp $env:ENGINE_JAR -d .build src/ItchHistory.java src/ItchShadow.java
if ($LASTEXITCODE -ne 0) { throw 'ItchShadow compile failed' }
java -Xmx2g -cp ".build;$env:ENGINE_JAR" ItchShadow $Archive AAPL 09:31:00 data/aapl-shadow 1 $EngineRevision reference 09:25:00
$ShadowExit = $LASTEXITCODE
Get-Content data/aapl-shadow/report.json | ConvertFrom-Json | ConvertTo-Json -Depth 6
py -3 -m unittest discover -s tests -p test_shadow.py -v
```

Use a fresh output directory with an existing parent. On macOS or Linux use `:` as the classpath separator. For a cohort, pass an `ItchHistory` `symbols.csv` instead of a ticker and the number of rows to use. Pass `feed` for the file-order control. Exit codes are `0` for a nonempty successful comparison, `1` for a mismatch and `2` for a data gap or an empty comparison. The options for the local browser are in the [workbench instructions](itch-workbench.md).

See the [recorded checks](../results/itch-shadow/README.md) for the AAPL window and the 1,000-stock control.

For the complete archive and every stock locate, use [the full-session runner](itch-shadow-day.md).
