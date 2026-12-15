# Benchmark guide

Read the reports in this order to follow the Nasdaq sample from source messages to Java matching. The default benchmark machine in this repository is an Apple M5 with 16 GiB of memory. A run on a different machine identifies it in its own report. Data source, revision, JVM settings, pacing, and journal policy are recorded per experiment.

## 1. Read the feed before interpreting the load

The [opening replay](nasdaq-opening/README.md) separates the opening auction print from continuous prints and from book updates. For AAPL, the opening cross was 380,253 shares at $277.75, while its biggest book-update second in that same window was at 09:30:03. The auction spike measures shares exchanged. The book-update track counts the messages the book must process.

In the [session chart](nasdaq-itch-day/README.md), read the three left-hand tracks together. The 15:50 peak is in published trade count. The largest share volume is in the 16:00 auction. The largest book-update second starts two seconds later. This split is why the [closing book replay](nasdaq-itch-close/README.md) tests a different workload from the five-minute print-aggregation test.

## 2. Check the engine's result

The [maker-validation report](itch-shadow/README.md) shows the same history producing different makers when price ties are resolved by file order instead of the reference-order model used in the test. The actual IOC limit supplied to Java is independent of the reported trade price, so the check can detect a different maker or execution price. Hidden orders and the original aggressor's instructions remain outside this comparison.

## 3. Check timing on the same execution path

| Report | Timed path | Use its numbers for |
| --- | --- | --- |
| [Trade export](nasdaq-itch-export/README.md) | Decode, maintain pricing state, and write CSV | Export throughput and worker tuning |
| [Original-speed book replay](nasdaq-itch-close/README.md) | Mutate a public visible-book reconstruction | Feed-side reconstruction lag |
| [Offline Java matching](itch-shadow-full-eviction/README.md) | Decode and replay into the matching core without pacing, before and after terminal-cache eviction | Full-archive processing cost and CPU, memory and GC observations |
| [Original-speed Java matching](itch-shadow-1x/README.md) | Schedule by source timestamps and replay into the matching core | Pending updates and latency during the burst |
| [Terminal cache change](itch-shadow-cache-eviction/README.md) | Same 30-minute 1× scenario with one cache policy change | The effect of removing cache-triggered order-book reloads |
| [Full funded session](itch-funded-day/README.md) | All stock locates through the ledger and eight worker journals | Bulk throughput, durable writes and independent journal read-back |
| [Full-day journal comparison](itch-funded-optimized/README.md) | Two unpaced funded runs with eight journals | Compare the whole file, the slowdown near 15:30 and host memory samples |
| [Journal analysis](itch-load-study/README.md) | Join the eight journals to source frames by ordinal | Cancellation causes, displayed liquidity, simulated failover, recovery windows and storage costs |
| [Worker routing trials](itch-worker-trials/README.md) | Three full-speed windows with funded matching, durable journals and scheduled ownership handoffs | Compare original placement, static reassignment and a ninth worker |
| [Shared dispatch buffers](itch-dispatch/README.md) | Same eight workers and journal outputs with fixed or shared buffer credits | Measure how much reader blocking shifts into final drain |
| [Text journal encoding](itch-codec/README.md) | Same funded input with baseline and reusable text encoders | Allocation, GC, throughput, byte compatibility and recovery |
| [Funded AAPL replay](itch-ledger-aapl/README.md) | ITCH-derived orders through the Java ledger and durable journal | Same-input journal cost and recovery at the commit boundary |
| [Application and HTTP](local-validation/README.md) | Generated client requests through the normal application path | Admission, journal, acknowledgements and recovery |

On the [30-minute chart](itch-shadow-1x/README.md), the gap between scheduled and completed work is the queue of overdue updates. An arrival spike can be brief while the lag remains high for seconds afterward. The [close-up analysis](itch-shadow-1x/bottleneck-analysis.md) separates the initial processing shortfall from the full-GC interruption. The [cache comparison](itch-shadow-cache-eviction/README.md) shows the backlog draining sooner after avoiding terminal-history rebuilds. The same plots still expose a real closing capacity limit.

The [older 1,000-stock profile](historical) and [500-stock synthetic load](nasdaq-500-m5-1x/README.md) use narrower workloads. [Coinbase](live) and the [IEX and Binance checks](local-validation/README.md) document separate sources and their coverage.

The [ledger and journal design](https://github.com/seriouslynot/java-trading-system/blob/main/docs/itch-ledger-journal-plan.md) describes how to use ITCH arrivals with funded test accounts and verify durable acknowledgement and restart.
