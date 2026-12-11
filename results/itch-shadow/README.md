# Nasdaq ITCH maker-selection validation

Ran on December 11, 2026 on the local Mac using JDK 21, `java-trading-system` at `2ae1ee0` and the adapter in this checkout. All windows use `America/New_York`. The elapsed time covers decoding, warmup from the archive start, core operations and the ending book check. Archive hashing, cohort generation and report writing are outside that timer. The CLI runs overlapped, so the timings describe these runs.

| Input | End exclusive | Source book updates in window | Compared / displayed E+C | Matched | Different | Ending books matched | Wall time |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2025-12-10 AAPL, 09:25 onward, reference order | 09:31:00 | 56,853 | 959 / 976 | 959 | 0 | 1 | 4.337 s |
| 2019-07-30 1,000 stocks, reference order | 09:31:00 | 1,727,322 | 45,966 / 46,866 | 45,966 | 0 | 1,000 | 4.377 s |
| 2019-07-30 same cohort, file order | 09:31:00 | 1,727,322 | 45,966 / 46,866 | 44,746 | 1,220 | 1,000 | 5.996 s |

The AAPL sample excluded 17 `C` records and counted 341 non-displayed `P` records and one opening `Q` separately. The 1,000-stock reference run excluded 900 `C` records and counted 18,694 `P` records and 1,000 opening `Q` records separately. Seven AAPL order updates and 1,641 cohort order updates introduced orders above the engine limits. No eligible `E` comparison was excluded by those orders in these runs.

The first file-order discrepancy is NBEV at 09:30:00.085688397, file frame 10,457,492, match `71317`. Nasdaq reports maker `4651415` for 15 shares at USD 3.72. The inferred IOC filled 15 shares at USD 3.72 against maker `8885119` and left the expected maker's 15 shares untouched. The adapter re-seeds the affected symbol from the feed after a discrepancy, so an ending book match can coexist with earlier discrepancies.

The recorded experiment covers the matching core and the observable maker result. The 2019 comparison counts reproduce the supplied Windows reference and file-order counts. Reseeding counts differ because the adapter batches queue-order repairs at affected price levels. The full-day, ledger, journal and inbound-order reconstruction experiments are pending.

- [Input manifest](manifest.json)
- [AAPL report](aapl-reference.json)
- [1,000-stock reference report](cohort-reference.json)
- [1,000-stock file-order report](cohort-feed.json)
