# Full Nasdaq session through funded trading cores

On December 10, 2025, the Nasdaq sample contained 846,781,990 frames and 833,317,160 visible book updates across 12,114 directory symbols. This offline run read the complete archive, exercised reservations and settlement in `TradingCore`, and forced eight worker journals to disk. The [source counts by second](../itch-shadow-day/source-seconds.csv) matched the previous archive scan byte for byte. [Run report](report.json) · [Source hash and measurements](summary.json)

| Check | Result |
| --- | ---: |
| Comparable displayed executions matching the expected maker | 15,953,991 / 15,953,991 |
| Ending supported books and frozen balances checked | 12,114 / 12,114 |
| Journal rows verified on read-back | 1,055,115,457 |
| Journal storage | 82,521,424,051 bytes (76.85 GiB) |
| Generated ledger postings | 63,914,836 |
| File forces across eight workers | 128,801 |
| Mean duration per force | 5.07 ms |

The source identifies visible orders. The adapter supplies test balances for maker and taker roles and infers IOC direction and quantity. Across the file, 39 displayed executions occurred in crossed states. Another 526,133 price-override executions reduced visible quantity. Those events, hidden prints and auctions sit outside the IOC settlement comparison. The adapter counted 8,143 order additions outside engine limits. It carried synthetic account totals across 245 book rebuilds. Funding entries include the balances carried into those new epochs. [Execution rules and commands](../../docs/itch-ledger-replay.md#full-session-with-sharded-journals)

[What did the journals add?](../itch-load-study/README.md) Follow a quote through thousands of replacements, see which worker held up the reader and estimate how much state a standby would need to replay.

## Interpreting the clocks

The JVM monotonic timer measured **57 min 18.26 s** for decoding, matching, ledger operations, journal writes, final forces and ending-book checks. That works out to **242,366 source updates/s** and **306,875 journal records/s**. The external macOS timer reported **2 h 16 min 50.68 s**. The last process sample was at 3,430.11 seconds. A later [clock check](../itch-funded-optimized/README.md#clocks-and-limits) found about 80 minutes of host sleep during the baseline. The JVM timer is used for the [full-session comparison](../itch-funded-optimized/README.md). [Process log](full.log) · [Sample history](resources.csv)

The [earlier matching-only run](../itch-shadow-full-eviction/README.md) measured 37 min 24.29 s on the JVM clock. Here the heap limit was 9 GiB and the terminal history threshold was fixed at 256 per symbol. The earlier run used 8 GiB and adaptive eviction starting at 2,000. These configuration changes and concurrent host activity limit attribution of the timing difference to disk. The [paired AAPL run](../itch-ledger-aapl/README.md) isolates the force policy on identical commands.

Worker forces took 653.34 seconds summed across parallel workers. Reader waits and garbage collection can overlap these intervals. The JVM reported 609.32 seconds of GC pauses, the longest lasting 3.29 seconds, with zero full collections. [GC log](gc.log)

## What was verified after the run

A separate 69.95-second audit checked all eight files, including inner CRCs, sequence continuity, funding carry, aggregate posting counts and source ordinal ordering. It re-executed the **4,149,816 AAPL commands** in fresh trading cores and compared each resulting record. The audit checked AAPL cash and share totals after fills and produced 323,324 postings. Other symbols received the streaming integrity and balance checks. Process restart for the sharded files remains untested. [Audit](audit.json)

The default benchmark machine ran eight matching workers, six decoder threads, G1 with a 3 GiB initial heap and groups of up to 8,192 records per worker. The raw engine label `funded-local` identifies the build made before the source commits were recorded. [Replay source](https://github.com/seriouslynot/market-replay-lab/commit/f304b2e431587c1eaa1480b73584e1e15c70fb1d) · [Engine source](https://github.com/seriouslynot/java-trading-system/commit/73647822e61fd1d2471322aa521c3e968109b06c)
