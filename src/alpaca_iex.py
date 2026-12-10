"""Collect read-only Alpaca IEX trades and top-of-book quotes into an ordered replay tape."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import gzip
import hashlib
from heapq import merge
from http.client import IncompleteRead
import json
import os
from pathlib import Path
import re
from time import sleep, time as epoch_time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

SOURCE = "https://data.alpaca.markets/v2/stocks"
EXCHANGE_ZONE = ZoneInfo("America/New_York")
NS = 1_000_000_000


class MarketDataContractError(ValueError):
    """The market-data response cannot be turned into a lossless tape."""


class DenyRedirect(HTTPRedirectHandler):
    """Keep Alpaca credential headers on the documented market-data host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def timestamp_ns(text):
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z", text)
    if not match:
        raise ValueError("Expected a UTC Alpaca timestamp")
    second = int(datetime.fromisoformat(match[1]).replace(tzinfo=timezone.utc).timestamp())
    return second * NS + int((match[2] or "").ljust(9, "0"))


def utc(ns):
    second, fraction = divmod(ns, NS)
    return datetime.fromtimestamp(second, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + f".{fraction:09d}Z"


def boundaries(day, start, end):
    return tuple(int(datetime.combine(day, t, EXCHANGE_ZONE).timestamp()) * NS for t in (start, end))


def read_page(request, opener):
    for attempt in range(3):
        try:
            with opener.open(request, timeout=20) as response:
                return response.read()
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            reset = exc.headers.get("X-RateLimit-Reset", "")
            delay = max(1, int(reset) - epoch_time() + .5) if exc.code == 429 and reset.isdigit() else 2 ** attempt
            sleep(min(65, delay))
        except (IncompleteRead, URLError, TimeoutError):
            if attempt == 2:
                raise
            sleep(2 ** attempt)


def normalized(route, row):
    if not isinstance(row, dict):
        raise MarketDataContractError("Expected an event object")
    fields = ("p", "s", "i", "x") if route == "trades" else ("bp", "bs", "bx", "ap", "as", "ax")
    for field in ("t", *fields):
        if field not in row:
            raise MarketDataContractError(f"Missing required field {field!r}")
        value = row[field]
        if field in {"p", "bp", "ap"}:
            valid = type(value) in (int, Decimal) and Decimal(value).is_finite() and value >= 0
        elif field in {"i", "s", "bs", "as"}:
            valid = type(value) is int and value >= 0
        else:
            valid = isinstance(value, str) and bool(value)
        if not valid:
            raise MarketDataContractError(f"Invalid type or value for field {field!r}")
    event = {"event": "trade" if route == "trades" else "quote", "time_utc": row["t"],
             "time_ns": timestamp_ns(row["t"]), "feed": "iex", "conditions": row.get("c", []),
             "tape": row.get("z")}
    if route == "trades":
        event.update(price=str(row["p"]), shares=row["s"], trade_id=row["i"], venue=row["x"])
    else:
        event.update(bid_price=str(row["bp"]), bid_size_lots=row["bs"], bid_venue=row["bx"],
                     ask_price=str(row["ap"]), ask_size_lots=row["as"], ask_venue=row["ax"])
    return event


class SliceDecoder:
    def __init__(self, route, symbol, start, stop):
        self.route, self.symbol, self.start, self.stop = route, symbol, start, stop
        self.events = []
        self.pages = 0
        self.previous = start - 1
        self.tokens = set()
        self.done = False

    def add(self, body):
        if self.done:
            raise MarketDataContractError("Unexpected response after the last page")
        self.pages += 1
        try:
            payload = json.loads(body, parse_float=Decimal)
            if not isinstance(payload, dict) or self.route not in payload:
                raise MarketDataContractError(f"Expected an object with the {self.route!r} field")
            symbols = payload[self.route]
            if symbols is None:  # The API may return no symbols for an empty slice.
                symbols = {}
            if not isinstance(symbols, dict) or symbols.keys() - {self.symbol}:
                raise MarketDataContractError(f"Expected {self.route} for {self.symbol} only")
            rows = symbols.get(self.symbol, [])
            if not isinstance(rows, list):
                raise MarketDataContractError(f"Expected event list for {self.symbol}")
            for index, row in enumerate(rows):
                try:
                    event = normalized(self.route, row)
                    timestamp = event["time_ns"]
                    if not self.start <= timestamp < self.stop or timestamp < self.previous:
                        raise MarketDataContractError("Event moved outside its window or source timestamp order")
                    self.previous = timestamp
                    self.events.append(event)
                except ValueError as exc:
                    raise MarketDataContractError(f"row {index + 1}: {exc}") from exc
            token = payload.get("next_page_token")
            if token is not None and (not isinstance(token, str) or not token or token in self.tokens):
                raise MarketDataContractError("Invalid or repeated Alpaca pagination token")
            self.done = token is None
            if token is not None:
                self.tokens.add(token)
            return token
        except MarketDataContractError as exc:
            raise MarketDataContractError(f"page {self.pages}: {exc}") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise MarketDataContractError(f"page {self.pages}: {type(exc).__name__}: {exc}") from exc

    def result(self, raw_path):
        if not self.done:
            raise MarketDataContractError("Raw slice ended before a terminal page")
        return self.events, {"route": self.route, "start_utc": utc(self.start),
                             "end_exclusive_utc": utc(self.stop), "rows": len(self.events), "pages": self.pages,
                             "raw_file": raw_path.name, "sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()}


def download_slice(route, symbol, start, stop, headers, raw_path, page_size):
    query = {"symbols": symbol, "feed": "iex", "start": utc(start), "end": utc(stop - 1),
             "limit": page_size, "sort": "asc"}
    decoder = SliceDecoder(route, symbol, start, stop)
    opener = build_opener(DenyRedirect())
    with gzip.open(raw_path, "wt", encoding="utf-8") as raw_file:
        while True:
            request = Request(f"{SOURCE}/{route}?{urlencode(query)}", headers=headers)
            body = read_page(request, opener)
            raw_file.write(json.dumps(body.decode("utf-8", "surrogateescape")) + "\n")
            token = decoder.add(body)
            if token is None:
                break
            query["page_token"] = token
    return decoder.result(raw_path)


def restore_slice(route, symbol, start, stop, raw_path, receipt):
    if hashlib.sha256(raw_path.read_bytes()).hexdigest() != receipt.get("sha256"):
        raise MarketDataContractError("Raw slice hash differs from its report")
    decoder = SliceDecoder(route, symbol, start, stop)
    with gzip.open(raw_path, "rt", encoding="utf-8") as raw_file:
        for line in raw_file:
            page = json.loads(line)
            if not isinstance(page, str):
                raise MarketDataContractError("Expected a stored response string")
            decoder.add(page.encode("utf-8", "surrogateescape"))
    events, detail = decoder.result(raw_path)
    if any(receipt.get(key) != value for key, value in detail.items()):
        raise MarketDataContractError("Restored slice differs from its report")
    return events, detail


def load_slice(route, symbol, start, stop, headers, raw_path, page_size, receipt):
    if receipt is not None:
        try:
            events, detail = restore_slice(route, symbol, start, stop, raw_path, receipt)
            return events, dict(detail, reused=True)
        except (OSError, ValueError, EOFError):
            pass  # An unverifiable slice must be fetched again in full.
    return download_slice(route, symbol, start, stop, headers, raw_path, page_size)


def event_summary(route, events, pages):
    first = events[0]["time_utc"] if events else None
    last = events[-1]["time_utc"] if events else None
    result = {"status": "PASS" if events else "NO_USABLE_EVENTS",
              "rows": len(events), "pages": pages, "first": first, "last": last}
    if route == "trades":
        identities = [(r["venue"], r["trade_id"], r["time_ns"]) for r in events]
        duplicates = len(identities) - len(set(identities))
        result.update(venue_counts=dict(Counter(r["venue"] for r in events)), duplicate_identities=duplicates)
        if duplicates:
            result["status"] = "DUPLICATE_TRADE_IDENTITIES"
        if events:
            price = [Decimal(event["price"]) for event in events]
            result.update(shares=sum(event["shares"] for event in events), open=str(price[0]), close=str(price[-1]),
                          high=str(max(price)), low=str(min(price)))
    else:
        result.update(bid_venue_counts=dict(Counter(r["bid_venue"] for r in events)),
                      ask_venue_counts=dict(Counter(r["ask_venue"] for r in events)))
    return result


def collect(symbol, day, start, end, raw_dir, output, credentials, page_size=2500, *, resume=False):
    begin, until = boundaries(day, start, end)
    if not 0 < until - begin <= 24 * 3600 * NS or not 1 <= page_size <= 10000:
        raise ValueError("Use a same-day positive time window and page size between 1 and 10000")
    if not re.fullmatch(r"[A-Z0-9.]{1,12}", symbol):
        raise ValueError("Expected a single stock symbol")
    run = {"source": SOURCE, "symbol": symbol, "feed": "iex", "trade_date_et": day.isoformat(),
           "timezone": EXCHANGE_ZONE.key, "start_utc": utc(begin), "end_exclusive_utc": utc(until),
           "raw_dir": str(raw_dir.resolve()), "page_size": page_size}
    report_path = output / "report.json"
    receipts = {}
    if resume:
        prior = json.loads(report_path.read_text(encoding="utf-8"))
        if prior.get("status") != "INCOMPLETE" or any(prior.get(key) != value for key, value in run.items()):
            raise ValueError("Resume requires a matching INCOMPLETE report and its original raw directory")
        receipts = {row["raw_file"]: row for row in prior["slices"]}
    else:
        raw_dir.mkdir(parents=True, exist_ok=False)
        output.mkdir(parents=True, exist_ok=False)
    headers = {"APCA-API-KEY-ID": credentials[0], "APCA-API-SECRET-KEY": credentials[1],
               "Accept": "application/json"}
    # Nonoverlapping slices allow concurrency while preserving nanosecond boundary and pagination checks.
    step = 60 * 60 * NS
    slices = [(left, min(left + step, until)) for left in range(begin, until, step)]
    streams = {"trades": [], "quotes": []}
    evidence = []
    errors = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = []
        for index, (left, right) in enumerate(slices):
            for route in streams:
                raw = raw_dir / f"{route}-{index:02}.jsonl.gz"
                future = pool.submit(load_slice, route, symbol, left, right, headers, raw, page_size, receipts.get(raw.name))
                jobs.append((route, index, raw, future))
        for route, index, raw, future in jobs:
            try:
                events, detail = future.result()
                streams[route].extend(events)
                evidence.append(detail)
            except (OSError, ValueError, IncompleteRead) as exc:
                errors.append({"stage": "decode_or_validate" if isinstance(exc, MarketDataContractError) else "download",
                               "route": route, "endpoint": f"{SOURCE}/{route}", "slice": index,
                               "raw_file": str(raw.resolve()), "type": type(exc).__name__, "reason": str(exc),
                               "http_status": exc.code if isinstance(exc, HTTPError) else None})

    result = dict(run, captured_at_utc=datetime.now(timezone.utc).isoformat(), slices=evidence, errors=errors)
    for route, events in streams.items():
        result[route] = event_summary(route, events, sum(row["pages"] for row in evidence if row["route"] == route))
    success = not errors and all(result[route]["status"] == "PASS" for route in streams)
    result["status"] = "PASS" if success else "INCOMPLETE"
    if success:
        tape = output / "events.jsonl.gz"
        with gzip.open(tape, "wt", encoding="utf-8") as dest:
            for event in merge(*streams.values(), key=lambda row: row["time_ns"]):
                dest.write(json.dumps(dict(event, symbol=symbol), separators=(",", ":")) + "\n")
        result["replay_tape_sha256"] = hashlib.sha256(tape.read_bytes()).hexdigest()
    temp_report = output / "report.json.tmp"
    temp_report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    temp_report.replace(report_path)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="AAPL")
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--start", type=time.fromisoformat, default=time(9, 30))
    parser.add_argument("--end", type=time.fromisoformat, default=time(16))
    parser.add_argument("--raw-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--resume", action="store_true", help="reuse verified slices from a matching INCOMPLETE run")
    args = parser.parse_args()
    credentials = (os.getenv("APCA_API_KEY_ID"), os.getenv("APCA_API_SECRET_KEY"))
    if not all(credentials):
        parser.error("Set the Alpaca Paper API key and secret in the local environment.")
    result = collect(args.symbol, args.date, args.start, args.end, args.raw_dir, args.output, credentials, resume=args.resume)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
