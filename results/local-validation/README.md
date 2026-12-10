# Local validation runs

Recorded December 9, 2026 on one Apple M5 with 16 GB of memory and Java 21. The Java build passed 164 tests (144 core and 20 application). The replay suite passed ten tests, including the local HTTP integration. JSON records identify the tested revisions, local modifications and binary hashes where applicable.

| Run | Tested path | Result |
| --- | --- | --- |
| Synthetic HTTP baseline | 120 planned requests/s for 10 seconds, local HTTP, matching, ledger and GROUP journal | 1,200 successes per trial, zero rejections or timeouts, round-trip P99 10.00 and 8.66 ms. Queue samples and final depth were zero. Balances and reconciliation agreed after restarting on the same journal. |
| Nasdaq AAPL fixed sample | July 30, 2019, 09:31:00–09:31:05 ET | A passed 471 source-event checks. B passed eight market-driven synthetic scenarios and recovered them from the journal. C had zero comparable original-order cases out of 106 recorded executions. |
| Alpaca IEX archive reuse | December 8, 2026, AAPL, 14 stored slices | 19,555 trades and 303,242 top-of-book quotes rebuilt offline. The uncompressed tape hash matched the original. |
| Binance full-day archive | December 8, 2026 UTC, BTCUSDT, ETHUSDT and SOLUSDT | 6,445,847 events decoded and applied in 8.094 s. This measures archive and market-state processing. |
| Binance historical peak | Original timing for the busiest second. Three TradingCore instances with ledger and GROUP journals, directly invoked | 4,127 observed market events triggered 8,254 synthetic commands per trial. Durable P99 30.18, 35.79 and 39.13 ms. Zero rejections and reconciliation anomalies. |

[HTTP trial 1](http-trial-1.json) · [HTTP trial 2](http-trial-2.json) · [Nasdaq acceptance](nasdaq-aapl.json) · [IEX offline rebuild](iex-offline-rebuild.json) · [Binance full day](binance-ordered-replay.json) · [Binance peak](binance-peak-engine-replay.json) · [Binance 100 ms bins](binance-peak-100ms.csv)

The fixed HTTP result covers a ten-second place-only workload. Mixed cancellations, prolonged load and capacity at the original equity opening peak require separate runs.
