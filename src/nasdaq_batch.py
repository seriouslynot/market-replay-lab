"""Capture and profile a bounded window for a ranked cohort of Nasdaq-listed symbols."""

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from csv import DictReader
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import gzip
from heapq import merge
import json
import os
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from alpaca_iex import DenyRedirect, EXCHANGE_ZONE, NS, SOURCE, boundaries, normalized, read_page, utc
from stock_acceptance import file_hash, git_version, write_json

PAPER = "https://paper-api.alpaca.markets/v2"
KEYS = ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY")
WINDOWS = (NS // 10, NS, NS * 60)


def credentials(path):
    if path:
        if path.is_symlink() or (os.name != "nt" and path.stat().st_mode & 0o077):
            raise ValueError("The local credentials file must be private (0600) and not a symlink")
        values = json.loads(path.read_text(encoding="utf-8"))
    else:
        values = os.environ
    if not all(isinstance(values.get(key), str) and values[key].strip() for key in KEYS):
        raise ValueError("Both Alpaca Paper credentials are required")
    if values[KEYS[0]].strip() == values[KEYS[1]].strip():
        raise ValueError("The Key ID and Secret Key must be distinct")
    return {"APCA-API-KEY-ID": values[KEYS[0]].strip(), "APCA-API-SECRET-KEY": values[KEYS[1]].strip(),
            "Accept": "application/json"}


class Alpaca:
    def __init__(self, headers):
        self.headers = headers
        self.opener = build_opener(DenyRedirect())

    def get(self, endpoint, params):
        url = f"{endpoint}?{urlencode(params)}"
        return read_page(Request(url, headers=self.headers), self.opener)

    def pages(self, route, symbols, params, archive):
        query = dict(params, symbols=",".join(symbols), limit=10000, sort="asc")
        tokens = set()
        with gzip.open(archive, "wt", encoding="utf-8") as out:
            while True:
                raw = self.get(f"{SOURCE}/{route}", query)
                out.write(json.dumps(raw.decode("utf-8", "surrogateescape")) + "\n")
                payload = json.loads(raw, parse_float=Decimal)
                if not isinstance(payload, dict) or route not in payload:
                    raise ValueError(f"Invalid {route} response")
                rows = payload[route] if payload[route] is not None else {}
                if not isinstance(rows, dict) or any(s not in symbols or not isinstance(v, list) for s, v in rows.items()):
                    raise ValueError(f"Unexpected symbol or rows in {route} response")
                yield rows
                token = payload.get("next_page_token")
                if token is None:
                    break
                if not isinstance(token, str) or not token or token in tokens:
                    raise ValueError(f"Invalid or repeated {route} pagination token")
                tokens.add(token)
                query["page_token"] = token


def chunks(values, size):
    for index in range(0, len(values), size):
        yield values[index:index + size]


def last_session(client, asof, raw):
    local_now = datetime.now(EXCHANGE_ZONE)
    end_day = min(asof, local_now.date()) if asof else local_now.date()
    response = client.get(PAPER + "/calendar", {"start": str(end_day - timedelta(days=10)), "end": str(end_day)})
    raw.write_bytes(response)
    days = json.loads(response)
    if not isinstance(days, list):
        raise ValueError("Invalid calendar response")
    completed = [entry for entry in days if datetime.combine(date.fromisoformat(entry["date"]),
                 time.fromisoformat(entry["close"]), EXCHANGE_ZONE) <= local_now - timedelta(minutes=15)]
    if asof:
        completed = [entry for entry in completed if entry["date"] == str(asof)]
    if not completed:
        raise ValueError("No completed regular trading session matched the requested date")
    return max(completed, key=lambda entry: entry["date"])


def equity_name(name):
    return re.search(r"\b(?:common (?:stock|shares?)|ordinary shares?)\b", name, re.I) and not re.search(
        r"\b(?:warrants?|preferred|units?|rights|ETF|ETN|depositary|depository)\b", name, re.I)


def listing_candidates(client, listing, raw):
    if listing:
        archive = raw / "nasdaqlisted.txt"
        archive.write_bytes(listing.read_bytes())
        with archive.open(encoding="utf-8-sig", newline="") as source:
            rows = DictReader(source, delimiter="|")
            candidates = {row["Symbol"] for row in rows if row["Test Issue"] == row["ETF"] == "N"
                          and re.fullmatch(r"[A-Z0-9.]{1,12}", row["Symbol"]) and equity_name(row["Security Name"])}
        return candidates, {"source": "Nasdaq Trader nasdaqlisted.txt", "sha256": file_hash(archive)}
    archive = raw / "assets.json"
    response = client.get(PAPER + "/assets", {"status": "active", "asset_class": "us_equity", "exchange": "NASDAQ"})
    archive.write_bytes(response)
    candidates = {row["symbol"] for row in json.loads(response) if row["class"] == "us_equity" and row["exchange"] == "NASDAQ"
                  and row["status"] == "active" and re.fullmatch(r"[A-Z0-9.]{1,12}", row["symbol"]) and equity_name(row["name"])}
    return candidates, {"source": PAPER + "/assets", "sha256": file_hash(archive)}


def cohort(client, day, feed, count, raw, listing):
    candidates, listing_evidence = listing_candidates(client, listing, raw)
    begin, end = boundaries(day, time.min, time(23, 59, 59))
    volume = {}
    for index, symbols in enumerate(chunks(sorted(candidates), 150)):
        params = {"feed": feed, "timeframe": "1Day", "adjustment": "raw", "start": utc(begin), "end": utc(end)}
        for payload in client.pages("bars", symbols, params, raw / f"rank-{index:02}.jsonl.gz"):
            for symbol, bars in payload.items():
                for bar in bars:
                    shares = bar["v"]
                    if not utc(begin)[:10] == bar["t"][:10] or symbol in volume or type(shares) is not int or shares < 0:
                        raise ValueError(f"Invalid or duplicate daily volume for {symbol}")
                    if shares:
                        volume[symbol] = shares
    ranked = sorted(volume, key=lambda symbol: (-volume[symbol], symbol))[:count]
    if len(ranked) < count:
        raise ValueError(f"Only {len(ranked)} eligible symbols had a daily bar for {day}")
    return {"eligibleListings": len(candidates), "positiveDailyBars": len(volume), "listingEvidence": listing_evidence,
            "selection": "Current NASDAQ listings filtered by common or ordinary share security names; ranked by same-date unadjusted daily volume on the selected feed",
            "symbols": ranked, "dailyVolumeShares": {symbol: volume[symbol] for symbol in ranked}}


def event_key(row):
    return row["time_ns"], row["symbol"]


def capture_batch(client, feed, symbols, start, end, archive, destination):
    market = {"feed": feed, "start": utc(start), "end": utc(end - 1)}
    records = []
    last = {}
    same_time = defaultdict(set)
    pages = 0
    for payload in client.pages("trades", symbols, market, archive):
        pages += 1
        for symbol, rows in payload.items():
            for row in rows:
                event = normalized("trades", row)
                stamp = event["time_ns"]
                previous = last.get(symbol, start - 1)
                if not start <= stamp < end or stamp < previous:
                    raise ValueError(f"Invalid timestamp continuity for {symbol}")
                if stamp != previous:
                    same_time[symbol].clear()
                identity = event["venue"], event["trade_id"]
                if identity in same_time[symbol]:
                    raise ValueError(f"Duplicate trade for {symbol}")
                same_time[symbol].add(identity)
                last[symbol] = stamp
                event.update(symbol=symbol, feed=feed)
                records.append(event)
    records.sort(key=event_key)
    with gzip.open(destination, "wt", encoding="utf-8") as output:
        for event in records:
            output.write(json.dumps(event, separators=(",", ":")) + "\n")
    return {"symbols": symbols, "rows": len(records), "pages": pages, "rawSha256": file_hash(archive),
            "tapeSha256": file_hash(destination)}


def profile(paths, destination, start, expected):
    bins = {width: defaultdict(lambda: [0, 0]) for width in WINDOWS}
    symbol_counts = Counter()
    venues = Counter()
    shares = 0
    with ExitStack() as stack, gzip.open(destination, "wt", encoding="utf-8") as out:
        streams = [stack.enter_context(gzip.open(path, "rt", encoding="utf-8")) for path in paths]
        for event in merge(*(map(json.loads, stream) for stream in streams), key=event_key):
            symbol_counts[event["symbol"]] += 1
            venues[event["venue"]] += 1
            shares += event["shares"]
            for width, window in bins.items():
                bucket = window[(event["time_ns"] - start) // width * width + start]
                bucket[0] += 1
                bucket[1] += event["shares"]
            out.write(json.dumps(event, separators=(",", ":")) + "\n")
    total = sum(symbol_counts.values())
    if not total or total != expected:
        raise ValueError("Merged trade count is empty or inconsistent with the batch receipts")
    peaks = {}
    for width, window in bins.items():
        peaks[str(width)] = {}
        for metric, index in (("trades", 0), ("shares", 1)):
            at, (trades, quantity) = max(window.items(), key=lambda item: (item[1][index], -item[0]))
            peaks[str(width)][metric] = {"startUtc": utc(at), "endExclusiveUtc": utc(at + width),
                                          "startEt": datetime.fromisoformat(utc(at)[:26] + "+00:00").astimezone(EXCHANGE_ZONE).isoformat(),
                                          "trades": trades, "shares": quantity}
    return dict(trades=total, shares=shares, activeSymbols=len(symbol_counts), tradesBySymbol=symbol_counts,
                tradesByVenue=venues, peaks=peaks, tapeSha256=file_hash(destination)), bins


def run(args):
    client = Alpaca(credentials(args.credentials))
    args.output.mkdir(parents=True, exist_ok=False)
    raw = args.output / "raw"
    raw.mkdir()
    summary = {"status": "INCOMPLETE", "source": SOURCE, "feed": args.feed, "listingExchange": "NASDAQ",
               "requestedDate": str(args.date) if args.date else None, "requestedSymbols": args.count,
               "code": git_version(Path(__file__).resolve().parents[1]), "batches": []}
    phase = "calendar"
    try:
        session = last_session(client, args.date, raw / "calendar.json")
        day = date.fromisoformat(session["date"])
        start, close = boundaries(day, time.fromisoformat(session["open"]), time.fromisoformat(session["close"]))
        end = min(close, start + args.minutes * 60 * NS)
        summary.update(dataDate=str(day), timezone=EXCHANGE_ZONE.key, startUtc=utc(start), endExclusiveUtc=utc(end),
                       tradeFilter="All trade messages returned by the selected feed within the displayed regular-session window; conditions preserved")
        phase = "cohort"
        selected = cohort(client, day, args.feed, args.count, raw, args.listing)
        write_json(args.output / "cohort.json", selected)
        paths = []
        for index, symbols in enumerate(chunks(sorted(selected["symbols"]), 25)):
            phase = f"trade batch {index + 1}"
            tape = args.output / f"batch-{index:02}.jsonl.gz"
            receipt = capture_batch(client, args.feed, symbols, start, end, raw / tape.name, tape)
            summary["batches"].append(receipt)
            paths.append(tape)
            print(f"{phase}: {len(symbols)} symbols, {receipt['rows']} trades", flush=True)
        phase = "merge and profile"
        report, bins = profile(paths, args.output / "events.jsonl.gz", start, sum(batch["rows"] for batch in summary["batches"]))
        summary.update(report, capturedAtUtc=datetime.now(timezone.utc).isoformat(),
                       missingSymbolSamples=sorted(set(selected["symbols"]) - set(report["tradesBySymbol"])))
        write_json(args.output / "window-counts.json", {str(width): [[stamp - start, *counts] for stamp, counts in sorted(window.items())]
                                                        for width, window in bins.items()})
        summary["status"] = "PASS"
    except (KeyError, OSError, ValueError) as error:
        summary["error"] = {"phase": phase, "type": type(error).__name__, "reason": str(error)}
        print(f"{phase}: {type(error).__name__}: {error}", flush=True)
    write_json(args.output / "report.json", summary)
    if summary["status"] == "PASS":
        print(json.dumps({key: summary[key] for key in ("dataDate", "feed", "activeSymbols", "trades", "shares", "peaks")}, indent=2))
    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials", type=Path)
    parser.add_argument("--listing", type=Path, help="optional Nasdaq Trader nasdaqlisted.txt snapshot")
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--feed", choices=("sip", "iex"), default="sip")
    parser.add_argument("--count", type=int, default=500)
    parser.add_argument("--minutes", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.count <= 500 or not 1 <= args.minutes <= 390:
        parser.error("Choose between 1 and 500 symbols and between 1 and 390 regular-session minutes")
    try:
        raise SystemExit(run(args))
    except (ValueError, OSError) as error:
        parser.error(str(error))
