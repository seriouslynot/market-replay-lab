# Market Replay Lab

Replay recorded market data and check a trading engine against it. This repository reads Nasdaq TotalView-ITCH, reconstructs the public order book, and uses observable execution records to check the Java matcher. [Java Trading System](https://github.com/seriouslynot/java-trading-system) owns order admission, matching, settlement, and recovery.

[219-minute Bitstamp L3 stress test](results/bitstamp-l3/bench-219/report.md) follows real crypto orders through the same Java matcher, including disconnect recovery, numeric limits and observed fill differences.

## Follow a market session

1. **Observe the market.** Open the [AAPL opening replay](results/nasdaq-opening/README.md) to see how the opening auction, continuous prints and order-book updates differ. The [local workbench](docs/itch-workbench.md) runs it from an archive on disk.
2. **Verify matching.** [Follow a Nasdaq execution into the Java core](docs/itch-shadow.md). The replay feeds visible orders and changes into the engine, then submits an immediate-or-cancel order to check which resting order trades. Direction and size are inferred from the ITCH execution. Maker reference, price and remaining shares are checked against the observed book.
3. **Settle and recover.** The [funded AAPL replay](results/itch-ledger-aapl/README.md) uses the Java ledger and durable journal. Follow its same-input comparison of force-each-command and group commit, then inspect the crash recovery.
   The [full funded session](results/itch-funded-day/README.md) extends this to all 12,114 symbols and checks the journal files after replay.
4. **Stress the matcher.** The [30-minute original-speed replay](results/itch-shadow-1x/README.md) includes both the 15:50 trade-count peak and the 16:00:02 book-update peak. The [terminal-history experiment](results/itch-shadow-cache-eviction/README.md) changes one policy and compares the same window before and after.

## Read the results

| Question | Start here | What to look for |
| --- | --- | --- |
| When does the feed get busiest? | [Session view and peak chart](results/nasdaq-itch-day/README.md) | Volume, trade prints and book updates peak at different times. |
| Does the engine pick the expected resting order? | [Matcher validation](results/itch-shadow/README.md) | Changing the order priority changes which maker trades, even at the same price. |
| Can the matcher stay close to the source clock? | [Closing-peak analysis](results/itch-shadow-1x/bottleneck-analysis.md) | Backlog rises during the burst, and a GC pause delays the catch-up. |
| What do the 76.85 GiB of journals add? | [Order lifetimes, worker load and recovery](results/itch-load-study/README.md) | Trace one quote across 23,983 price changes and compare the closing burst with sustained load. |
| When does a ninth worker help? | [Three windows and three routing policies](results/itch-worker-trials/README.md) | Compare the open, the sustained afternoon burst and the closing spike. |
| Can extra buffering relieve a busy worker? | [Shared buffer experiment](results/itch-dispatch/README.md) | W7 blocked the reader less, but total wait increased. |
| Can faster encoding preserve recovery? | [Text journal comparison](results/itch-codec/README.md) | Throughput rose 13.63% in one full-speed pair. All 16 journal streams matched byte for byte. |
| Did the full day get faster everywhere? | [Full-day journal comparison](results/itch-funded-optimized/README.md) | Throughput rose 19.6% overall. The same 40 million frames near 15:30 took 143 seconds longer. |
| How quickly can it drain an archive? | [Full-speed archive comparison](results/itch-shadow-full-eviction/README.md) | The same archive and worker settings isolate the measured before-and-after wall time and resource use. |

The [benchmark guide](results/README.md) maps each report to its timed path and explains how to read the plots. See [reproduction recipes](docs/replay-recipes.md) for Windows, fixed HTTP load, and the IEX and Coinbase experiments. [ITCH file walkthrough](docs/nasdaq-itch-file.md)
