# Offline Bitstamp L3 benchmark

Use macOS, JDK 22, Python 3 and an existing private capture. The [matching engine](https://github.com/seriouslynot/java-trading-system/tree/52d053892cde635840e2e906acafd49843246901) is compiled from a separate checkout. Put jackson-core and jackson-databind 3.1.7 plus jackson-annotations 2.21 in a local library directory.

From the capture directory containing markets.json, window.json, capture.ndjson, raw/, minutes/ and snapshots/, run the following with local paths.

```bash
export ENGINE=/path/to/java-trading-system
export LIBS=/path/to/jackson-jars
LAB=/path/to/market-replay-lab
bash "$LAB/src/bitstamp/run.sh" 8
```

For selected minutes set SELECTION to a JSON array of epoch millisecond minute starts and pass the array length. Retain the earlier files to initialize state. The script compiles original and higher-limit builds in the output directory. No source files in the engine checkout are modified.

The archived record-v1.mjs and record-v2.mjs read the [public market list](https://www.bitstamp.net/api/v2/markets/), public WebSocket order and trade channels and group=2 [REST snapshots](https://www.bitstamp.net/api/). The recorders expect markets.json on disk. Version 2 also expects select_minutes.py in its working directory. Neither recorder is launched by run.sh. The first recorder used streamed gzip. Version 2 writes independent compressed blocks and tracks source age. For legacy files, compile age.cpp with a C++17 compiler and -lz and redirect its output for the original raw files to old-age.txt before selecting minutes.

The public book and the engine consume separate observations. A creation is a candidate limit instruction, a delete cancels a live remainder, and a reported size change updates the reference book only. After a sequence break, the affected market waits for a fresh two-sided snapshot. The program compares fills as a multiset per market. Input order is preserved within a market, with eight workers in total.
