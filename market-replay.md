# Historical market data and acceptance

`market-replay-lab` downloads or reads source data, exports a bounded stock window, checks visible order changes and drives `java-trading-system` through local HTTP. `java-trading-system` owns matching, account reservation, settlement, journaling, recovery and reconciliation.

## Available stock data

The Nasdaq Stock Market uses America/New_York exchange time. The stock acceptance uses the regular US session, ordinarily 09:30 to 16:00 ET. Nasdaq's holiday schedule determines closures and early closes. At the availability check at 02:19 ET on December 9, 2026, the December 9 regular session had not started. The latest completed regular session was December 8 under the published calendar. Nasdaq separately operates an overnight session. [Calendar and sessions](https://www.nasdaq.com/market-activity/stock-market-holiday-schedule)

| Source | What it delivers | Starting state, identity and recovery | Availability used here |
| --- | --- | --- | --- |
| Nasdaq public TotalView-ITCH samples | Dated archives from the Nasdaq venue. Displayed order adds, replacements, reductions, deletes and executions, plus standalone trade and cross notices. | Rebuild from file start or use a separately supplied snapshot. Archive file ordinals, tracking numbers, order IDs and execution match IDs are distinct. The archive has no transport sequence or arrival timestamps. Fetch the original bytes again if a frame is damaged. | Anonymous public sample directory. The fixed fixture is July 30, 2019. The listing also contains some later samples, including June 12, 2026 by filename. No December 8, 2026 full-order sample was listed. [Public archive](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/) |
| Nasdaq Historical TotalView-ITCH daily product | Full order and trade records, normally T+1, for the Nasdaq venue. | Daily files through a secured site or SFTP. Replay the daily file from its starting state. | Subscriber product. December 8 was requested as an availability check and was not obtained. [Nasdaq product](https://www.nasdaq.com/products/data/equities/nasdaq) |
| Nasdaq real-time TotalView-ITCH | Nasdaq venue order-level display book and trade reports. | Glimpse can deliver a state image. MoldUDP64 carries transport sequence ranges and provides rerequests on documented connections. On unrecovered gaps, a book must be invalidated until a trusted rebootstrap. | Direct or entitled vendor feed with approved connectivity. No authorized live order-level stock feed was available for this run. [Glimpse FAQ](https://nasdaqtrader.com/content/technicalSupport/FAQs/Nasdaq_Glimpse_FAQ.pdf) · [MoldUDP64](https://nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/moldudp64.pdf) |
| Alpaca stock data | Basic access gives live IEX trades and quotes, and historical SIP trades and quotes after its stated delay. IEX is a different venue. | Subscription socket and historical REST queries. Trade IDs and quote fields are available, with no Nasdaq order reference or full Nasdaq depth snapshot. | Login and API credentials are required. The separately labeled Alpaca IEX replay reads trades and top-of-book quotes. It does not replace Nasdaq order-level data. [Alpaca market data FAQ](https://docs.alpaca.markets/us/v1.4.2/docs/market-data-faq) |
| Coinbase historical capture in this repository | The previous BTC-USD capture used public trade events and one REST Level 3 snapshot on Coinbase Exchange. | Snapshot sequence and observed trade maker IDs support isolated snapshot-backed cases. The capture lacked the intervening full order lifecycle. | Separate digital-asset evidence. Coinbase's full subscription returned an authentication requirement during that run. It contributes zero stock acceptance cases. |

## Source and transformations

The existing opening study selected `07302019.NASDAQ_ITCH50.gz` explicitly. Its statistics were computed from the supplied archive, while the chart's year was supplied independently with `--session`. `ItchHistory` counted and aggregated events. `ItchPeak` applied visible changes to an in-memory book, retaining displayed prices on adds and replaces. It did not export real execution prices or send Nasdaq events to `java-trading-system`. `JavaMatchingTarget` handled the separate Coinbase sample with the standalone matching engine class.

The stock acceptance requires the official filename date to match the requested date. ITCH messages encode time since midnight and do not carry a date. The manifest hashes the exact local raw bytes, identifies a prefix as such, records the observed end boundary and stores protocol, origin, units, filters, code and executable revisions. A complete archive and a continuous prefix through the chosen end are both accepted. A prefix never speaks for the remaining session.

The exporter records the opening displayed orders, then full normalized events with physical file ordinal, event time, tracking field, order and replacement references, match reference, source price and quantity, and before and after resting order state. Archive arrival time and transport sequence remain null. Prices and amounts use integer 1/10,000 USD units and equity sizes use whole shares. Stock prices cross into `java-trading-system` only when exactly representable in cents. Fractional Coinbase sizes are a separate adapter contract and are not reused for equities.

| ITCH frame | Normalized meaning |
| --- | --- |
| A/F | Displayed add, with MPID on F |
| X/D | Partial size reduction or deletion of the current reference |
| U | Replace the old reference with the new one, using new price, quantity and arrival priority |
| E/C | Execute a displayed order. E uses the reliable resting price, C uses the execution price carried by the frame. C retains its printability flag. |
| P/Q | Standalone non-cross trade or auction cross. Neither mutates the displayed order index by itself. |
| B | Trade break with reference to the affected print. It does not restore displayed orders. |

A decreasing archive timestamp, duplicate order or match identity, missing displayed reference, invalid reduction, damaged frame or EOF before the requested end stops acceptance. An archive supplies no transport sequence, so the reader cannot detect every omitted but well-formed frame. The local prefix manifest cannot supply an independent checksum for the bytes outside the captured prefix. A new live connector must compare transport sequences, rerequest gaps, and wait for a fresh trusted snapshot after an unrecoverable gap. No such connector was run here.

## Acceptance results and evidence

- **A** independently reapplies the normalized wire fields in Python and compares each supported order transition with the Java export. Fixed fixture assertions pin the price and size at known events. There is no separately disseminated official snapshot for the exact acceptance window.
- **B** uses evenly spaced displayed adds for timing, price and size references. It sends explicitly constructed limit orders and cancellations to `java-trading-system` over localhost. It checks expected price-time results, partial and terminal states, cash and inventory reserve and release, net settlement, trade postings and idempotency. It forcibly stops the process and verifies the same acknowledged state, journal sequence and reconciliation after restart. Its timing measures the serial scenario path through HTTP and durability, so it does not estimate capacity at the raw feed peak.
- **C** reports the trades as independent market observations. An ITCH resting-order execution does not provide the original taking order. Hidden inputs and auctions have their own exclusion categories. An absence of comparable cases produces `INSUFFICIENT_OBSERVABILITY`, even when the mismatch count is zero.

Earlier references to `scripts/market-replay.py`, `MarketDerivedScenariosTest`, `historicalLoadBench` and downstream `CancelAdmissionTest` came from prototypes or outstanding local work. They are not commands on the checked repository revisions. The supported stock entry point is in the [README](README.md).
