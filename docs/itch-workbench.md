# Local ITCH Workbench

The workbench puts the Nasdaq historical feed and the local Java trading acceptance in one browser tab. It serves the interface on the loopback address and reads archives directly from the configured directory.

## Start it

Use Python 3.9 or later and JDK 21 or later. Build the executable JAR in the companion `java-trading-system` checkout with `./gradlew :app:bootJar :engine-core:jar` on macOS or Linux, or `.\gradlew.bat :app:bootJar :engine-core:jar` on Windows. Use the executable JAR in `app/build/libs` without the `-plain` suffix.

From the `market-replay-lab` checkout on macOS:

```sh
python3 src/itch_workbench.py \
  --java-home "$(/usr/libexec/java_home -v 21)" \
  --boot-jar ../java-trading-system/app/build/libs/app-0.1.0-SNAPSHOT.jar \
  --engine-jar ../java-trading-system/engine-core/build/libs/engine-core.jar \
  --input-dir "$HOME/Downloads"
```

On any platform with Java already on PATH, omit `--java-home`. Replace the JAR arguments with your build paths. Supply `--engine-revision` to record the core build revision in reports. The launcher compiles the ITCH readers and exports to its workbench directory automatically.

Open [the local workbench](http://127.0.0.1:8765/). Choose the archive, select a run mode and click **开始运行**. Accepted file names are the dated Nasdaq TotalView-ITCH 5.0 sample names `SMMDDYY-v50.txt.gz` and `MMDDYYYY.NASDAQ_ITCH50.gz`. Use `--input-dir` for another folder and click **刷新目录** if a download completes after the page is open.

| Mode | Work performed |
| --- | --- |
| 真实订单流验收 | Import displayed orders and updates into MatchingEngine and compare eligible Nasdaq executions. The report includes coverage and the first discrepancy. [Method and CLI](itch-shadow.md). |
| 账本与恢复测试 | Rebuild the visible book from ITCH and open the interactive replay. Select eligible adds from the last ten seconds of the chosen window for up to eight market-derived synthetic trading scenarios. Start a fresh local Java application using seeded demo accounts and a separate journal. Verify its fills, ledger and recovery. |
| 公开盘口窗口 | Verify and render the selected public Nasdaq book, opening or closing auction messages and continuous trading. |
| 全天成交 CSV | Decode the complete archive, recover execution prices and publish all reported trades as CSV. Supply `--rapidgzip /path/to/rapidgzip` to use the measured six-decoder, three-worker configuration. The built-in Java pipeline is used by default. |

The workbench accepts an exchange-time window of up to ten minutes for single-symbol replay. The default AAPL window of **09:24:59–09:30:05 ET** covers the opening in `S121025-v50.txt.gz`. The linked mode uses the market sample to test the local application and its own journal. The public ITCH tape supplies the visible Nasdaq book and exchange trade results.

Each run keeps its report, generated dashboard or CSV, and logs under `data/workbench` by default. Use `--runs` for a different directory and `--port` for a different port. The browser exposes each completed artifact through the run history. Stop the local server with Ctrl+C after the current job finishes.
