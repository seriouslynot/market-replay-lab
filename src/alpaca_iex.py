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
    event = {"event": "trade" if route == "trades" else "quote", "time_utc": row["t"],
             "time_ns": timestamp_ns(row["t"]), "feed": "iex", "conditions": row.get("c", []),
             "tape": row.get("z")}
    if route == "trades":
        event.update(price=str(row["p"]), shares=row["s"], trade_id=row["i"], venue=row["x"])
    else:
        event.update(bid_price=str(row["bp"]), bid_size_lots=row["bs"], bid_venue=row["bx"],
                     ask_price=str(row["ap"]), ask_size_lots=row["as"], ask_venue=row["ax"])
    return event


def download_slice(route, symbol, start, stop, headers, raw_path, page_size):
    query = {"symbols": symbol, "feed": "iex", "start": utc(start), "end": utc(stop - 1),
             "limit": page_size, "sort": "asc"}
    events = []
    page_tokens = set()
    pages = 0
    previous = start - 1
    opener = build_opener(DenyRedirect())
    with gzip.open(raw_path, "wt", encoding="utf-8") as raw_file:
        while True:
            request = Request(f"{SOURCE}/{route}?{urlencode(query)}", headers=headers)
            body = read_page(request, opener)
            payload = json.loads(body, parse_float=Decimal)
            raw_file.write(json.dumps(body.decode("utf-8"), ensure_ascii=False) + "\n")
            pages += 1
            for row in (payload.get(route) or {}).get(symbol, []):
                event = normalized(route, row)
                timestamp = event["time_ns"]
                if not start <= timestamp < stop or timestamp < previous:
                    raise ValueError(f"{route} moved outside its window or source timestamp order")
                previous = timestamp
                events.append(event)
            token = payload.get("next_page_token")
            if not token:
                break
            if token in page_tokens:
                raise ValueError(f"{route} repeated an Alpaca pagination token")
            page_tokens.add(token)
            query["page_token"] = token
    digest = hashlib.sha256(raw_path.read_bytes()).hexdigest()
    return events, {"route": route, "start_utc": utc(start), "end_exclusive_utc": utc(stop),
                    "rows": len(events), "pages": pages, "raw_file": raw_path.name, "sha256": digest}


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


def collect(symbol, day, start, end, raw_dir, output, credentials, page_size=2500):
    begin, until = boundaries(day, start, end)
    if not 0 < until - begin <= 24 * 3600 * NS or not 1 <= page_size <= 10000:
        raise ValueError("Use a same-day positive time window and page size between 1 and 10000")
    if not re.fullmatch(r"[A-Z0-9.]{1,12}", symbol):
        raise ValueError("Expected a single stock symbol")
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
                future = pool.submit(download_slice, route, symbol, left, right, headers, raw, page_size)
                jobs.append((route, index, future))
        for route, index, future in jobs:
            try:
                events, detail = future.result()
                streams[route].extend(events)
                evidence.append(detail)
            except (OSError, ValueError, IncompleteRead) as exc:
                errors.append({"route": route, "slice": index, "type": type(exc).__name__,
                               "http_status": exc.code if isinstance(exc, HTTPError) else None})

    result = {"source": SOURCE, "symbol": symbol, "feed": "iex", "trade_date_et": day.isoformat(),
              "timezone": EXCHANGE_ZONE.key, "start_utc": utc(begin), "end_exclusive_utc": utc(until),
              "captured_at_utc": datetime.now(timezone.utc).isoformat(), "raw_dir": str(raw_dir.resolve()),
              "page_size": page_size, "slices": evidence, "errors": errors}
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
    (output / "report.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="AAPL")
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--start", type=time.fromisoformat, default=time(9, 30))
    parser.add_argument("--end", type=time.fromisoformat, default=time(16))
    parser.add_argument("--raw-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    credentials = (os.getenv("APCA_API_KEY_ID"), os.getenv("APCA_API_SECRET_KEY"))
    if not all(credentials):
        parser.error("Set the Alpaca Paper API key and secret in the local environment.")
    result = collect(args.symbol, args.date, args.start, args.end, args.raw_dir, args.output, credentials)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
