# What the 76.85 GiB journal tells us

One Nasdaq session produced **846,781,990 source messages** and **1,055,115,457 local journal rows**. The archive describes visible order activity. The journals preserve how this version of the adapter translated that activity into commands and what the funded engine returned. The difference matters when sizing a writer, debugging a replay or planning a recovery. This study reads the December 10, 2025 archive and the eight [funded replay files](../itch-funded-day/README.md). All times are New York time.

## Where the extra work comes from

The eight files contain **506,452,720 cancellation records**. Joining the source ordinal in each row to the original ITCH frame gives the following breakdown. The ITCH column describes the input event that triggered the work. [Per-worker counts](cancel-origins.csv) · [Totals and bytes](origin-totals.csv)

| ITCH input | Local cancels | What the adapter did |
| --- | ---: | --- |
| D — deletion | 283,391,909 | Removed a supported resting order |
| U — replacement | 222,568,710 | Removed the old reference before placing the replacement where supported |
| C — execution with a stated price | 299,683 | Removed the old order when its displayed size reached zero outside the IOC comparison |
| A or F — addition | 102,065 | Released resting orders when suspending a crossed book |
| E — execution | 90,353 | Repaired price-level priority before probing the maker |

The matcher report counts **506,350,655** cancels. The difference of **102,065** comes from direct core calls while suspending 245 books. The journal also records 24,718 test deposits, including re-funding after those transitions. These administrative rows explain why the adapter's counters and the durable command stream need separate labels. [Adapter source](../../src/ItchShadow.java) · [Funded report](../itch-funded-day/report.json)

**First optimization experiment.** Replacement frames with a cancellation accounted for **34.37 GB**, or **41.65%** of journal bytes. Of those frames, 222,568,707 also had a placement. Benchmark a single replacement record against the current cancel-plus-place pair. It must preserve the change of reference, the correct queue position, reservation release and reacquisition, and the recovered result. Measure encoded bytes, force time, replay cost and first differing maker. The 34.37 GB is the workload exposed to that change. Actual savings require encoding and testing it.

## Which quotes disappear?

Link each A or F add to subsequent U replacements using the explicit old and new references. A deletion ends the chain. An E or C counts as a visible execution, including non-printable C reductions. All **297,262,945** chains ended during the file. **283,216,872** ended in a deletion without an observed execution, or **95.27%** of starts. Of the 222,569,131 replacements, **99.63%** changed the price. These counts describe the visible Nasdaq book for this session. [Message definitions, sections 1.4.1–1.4.5](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification.pdf) · [Period totals](chains.csv) · [All 12,114 symbols](symbols.csv)

![CFA changes per minute, age distribution of deletions, and sampled top-of-book size](order-life.png)

**A recurring quote.** One CFA sell chain ran from 09:29:58.118554942 to 14:00:01.064318774. It held 100 shares, changed price 23,983 times and had zero observed fills. Each replacement linked to a cancellation of the previous local ID and a placement with the new public reference. Including the final deletion, this one chain produced 23,984 local cancels and 3,639,331 bytes across all its commands. The upper chart counts changes per minute. The feed does not disclose the trader's intent. [Minute aggregates in price units of USD × 10,000](cfa-minutes.csv) · [Linked row totals](study.json)

**Two different bursts.** Among deletions in the second beginning 15:50:00, 64.74% belonged to chains younger than 100 ms. At 16:00:02, 78.94% were at least ten minutes old. Of the 4,586,673 deletions in the first five seconds after 16:00, 98.12% came from chains started earlier. Use the first burst to exercise frequent creation and removal and the second to exercise mass release of older reservations. The delete message omits the reason for cancellation.

**Displayed liquidity.** At each whole second from 09:30 to 16:00 exclusive, sample the best bid and ask using only earlier frames. The lower chart divides the sum of eligible displayed shares by all displayed shares at those two prices over the 23,400 observations per symbol. The nested bands reset age at each new reference. On this measure, 55.6% of AAPL size and 11.5% of QQQ size had rested for at least a second. Age describes persistence up to the observation. Subsequent execution still depends on queue position and future flow. [Five-symbol depth sample](depth.csv)

**Large, short-lived orders.** A descriptive screen selects D messages with at least 10,000 shares remaining, no earlier execution in the chain and less than 100 ms since first add. It finds 314,465 cases across 472 symbols. That is **0.11% of deletions but 7.60% of deleted shares**. QYLD accounts for 108,800 cases and the top ten symbols account for 67.87%. The thresholds are exploratory. The screen provides test cases for reservation turnover and burst handling. Inferring manipulation would require evidence of ownership, intent and related trades.

## What happens when one worker falls behind?

![Recorded wait concentration and counterfactual row counts by routing policy](workers.png)

**Recorded behavior.** W7 wrote 14.23% of rows yet accounted for **84.26% of the reader's buffer wait**. W0 received the largest single-second burst, 338,455 rows. The upper chart distinguishes cumulative blocking from instantaneous peak load. The ten highest-volume symbols account for 11.06% of rows, led by QQQ with 25,691,450. Reader wait measures a blocked dispatch path. To identify its cause, instrument time spent per symbol in matching, queue repair, encoding and force, and correlate those intervals with GC. [Worker evidence](workers.csv) · [Per-symbol load](symbol-load.csv)

**Routing simulation.** Hold the actual journal rows and their source seconds fixed. Count each symbol's rows from 09:30 up to noon. Assign whole symbols in descending order of this count to the least-loaded worker. Evaluate noon through 16:00:05 exclusive. At each second take the largest row count on any worker. The lower chart shows the P99 and maximum of that series. The original simulation baseline uses the recorded owners, which were chosen from a full-day trade-print profile. [Model output](routing.csv)

| Assignment | Symbols moved | Largest worker total | P99 rows/s | Peak rows/s |
| --- | ---: | ---: | ---: | ---: |
| Recorded routing | 0 | 96,728,378 | 32,219 | 338,455 |
| Rebalance all by morning rows | 10,546 | 89,721,433 | 30,967 | 363,968 |
| Route W7 to W0 | 1,513 | 180,173,632 | 59,891 | 593,560 |
| Spread W7 across seven survivors | 1,513 | 100,699,721 | 34,488 | 442,152 |

Rebalancing all symbols lowered the largest cumulative load by 7.2% but **raised the peak by 7.5%** and moved 87% of the symbols. A better routing trial should penalize moves and include coincident bursts. For the simulated W7 outage, spreading its symbols reduced the peak by **25.5%** relative to sending all of them to W0. That still leaves a peak 30.6% above the healthy run. These are source-time work counts. The model assumes instant state availability and omits migration, network, replay and fencing costs. A live failover test must establish exclusive ownership and verify order and ledger sequences before admitting new commands.

## What must be recoverable?

At the busiest second, the files accumulated **111.49 MB** across all workers. The largest rolling **60-second** total was **1.175 GB** starting at **14:35:28**, well before the close. The largest such interval on any single worker held **169.12 MB**. Over five minutes the corresponding totals were **3.803 GB** and **555.68 MB**. These windows use the source time of the triggering frame. They size the possible work since a hypothetical checkpoint. Actual storage arrival times, replication lag, recovery time and lost acknowledgements need separate measurements. [Sliding windows from 1 to 900 seconds](tails.csv)

For a recovery drill, save a consistent book, balances, reference mapping, deduplication state and last durable sequence per owner. Restore the checkpoint and replay its tail into a standby. Compare state and posting digests with an uninterrupted control. Test the one-second closing spike and the sustained 14:35 interval independently. For the current bulk runner, the 8,192-row force cap says how writes were grouped. It supplies no client-acknowledgement or replica-loss guarantee.

### Retention decisions

| Artifact | What it can answer |
| --- | --- |
| Raw ITCH, profile, revisions and run configuration | Rebuild public chains, samples, and candidate order flow |
| Original worker journals | Identify the exact local order IDs, trades, results and sequence of administrative commands from this execution |
| Posting and account checks | Verify the ledger by reapplying funded commands. The worker files store journal commands and outcomes. The posting sink counted postings during this run. |
| Per-worker metrics and GC log | Recover measured timings and waits. The journal rows have a source ordinal and lack a per-row force timestamp. |
| Aggregates and file hashes | Compare later runs and identify changed files. Full state restoration requires the detailed records or reproducible inputs. |

A read-only probe compressed each of the eight files in independent 8 MiB blocks with zlib level 1 and checked every decompressed block against the input. The resulting payloads totaled **24.47 GiB** versus **76.85 GiB** raw, a **68.17%** reduction. Index and container overhead would be additional. The probe kept compressed blocks in memory only. Compression belongs on sealed segments away from the hot writer until append latency and restore cost have been measured. [Compression totals](archive.csv) · [Original journal hashes](journal-sha256.txt)

**Reproduction check.** Compare the four-worker prefix ending at 04:05 with the same frames of the eight-worker day. For all 4,544 shared symbols the ordered per-symbol journal hashes agree. The shorter run has 15,140 additional rows because its final book check initializes two accounts for each of 7,570 still-empty symbols. A byte comparison of whole worker files would conflate routing and finalization with trading behavior. The verified prefix does not establish exact regeneration of the remaining day. [Prefix comparison](prefix.json) · [Reproduction instructions](reproduce.md)
