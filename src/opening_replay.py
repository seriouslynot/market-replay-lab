"""Verify and render a bounded Nasdaq ITCH opening window as an offline dashboard."""

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date
from heapq import nlargest, nsmallest
import json
from pathlib import Path
import subprocess
from typing import Protocol

from stock_acceptance import (
    NS, SOURCE, EXEC_TYPES, file_hash, git_version, load_opening, metadata_for_raw,
    shadow, time_ns, verify_book, write_json,
)

SPEC = "https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification.pdf"
BOOK_MESSAGES = frozenset("AFEXDUC")
CONTROL_MESSAGES = frozenset("SHI")
METRICS = ("auction_shares", "continuous_shares", "book_updates")


@dataclass
class MarketWindow:
    """Normalized source events in sequence, with the state before the first frame."""

    opening_orders: dict
    opening_session: dict
    events: list
    export_receipt: dict


class MarketSource(Protocol):
    """Future real-time adapters can replay a bounded, gap-checked capture here.

    Declare only capabilities supported by the feed. An order-depth window
    requires an initial book and contiguous changes. Unsupported fields use null.
    """

    capabilities: frozenset

    def read_window(self, symbol: str, start: str, end: str, output: Path) -> MarketWindow:
        ...


@dataclass
class ItchArchive:
    path: Path
    classes: Path
    java: str
    capabilities = frozenset(("order_depth", "trades", "auction", "trading_status"))

    def read_window(self, symbol, start, end, output):
        result = subprocess.run(
            [self.java, "-cp", str(self.classes), "ItchWindow", str(self.path), str(output),
             symbol, start, end, "--session"],
            capture_output=True, text=True,
        )
        if result.returncode:
            raise ValueError(result.stderr.strip() or "ITCH exporter failed")
        with (output / "events.jsonl").open(encoding="utf-8") as source:
            events = [json.loads(line) for line in source]
        return MarketWindow(load_opening(output / "opening.tsv"),
                            json.loads((output / "session.json").read_text(encoding="utf-8")),
                            events, json.loads((output / "export.json").read_text(encoding="utf-8")))


class Depth:
    """Maintain aggregate shares and number of visible orders at each price."""

    def __init__(self, orders):
        self.levels = {"B": {}, "S": {}}
        for order in orders.values():
            self.adjust(order, 1)

    def adjust(self, order, direction):
        if order is None:
            return
        levels = self.levels[order["side"]]
        price = order["price_x10000"]
        shares, count = levels.get(price, (0, 0))
        shares += direction * order["remaining_shares"]
        count += direction
        if count:
            levels[price] = (shares, count)
        else:
            levels.pop(price)

    def snapshot(self):
        bids, asks = self.levels["B"], self.levels["S"]
        return {
            "bids": [[price, *bids[price]] for price in nlargest(5, bids)],
            "asks": [[price, *asks[price]] for price in nsmallest(5, asks)],
        }


def opening_frames(window, start, end):
    depth = Depth(window.opening_orders)
    previous_depth = depth.snapshot()
    initial = dict(window.opening_session, depth=previous_depth)
    buckets = [dict(time_ns_et=stamp, **dict.fromkeys(METRICS, 0)) for stamp in range(start, end, NS)]
    counts = Counter()
    frames = []
    crossings = []
    prior_ordinal, prior_stamp = 0, start
    for row in window.events:
        stamp, ordinal = row["event_ns_et"], row["file_ordinal"]
        if not prior_stamp <= stamp < end or ordinal <= prior_ordinal:
            raise ValueError(f"Unordered frame {ordinal} at {stamp}")
        prior_stamp, prior_ordinal = stamp, ordinal
        kind = row["message"]
        counts[kind] += 1
        bucket = buckets[(stamp - start) // NS]
        frame = {key: value for key, value in row.items() if value is not None and key not in (
            "before", "after", "tracking_number", "attribution", "wire_side", "price_basis")}
        if kind in BOOK_MESSAGES:
            bucket["book_updates"] += 1
            depth.adjust(row["before"], -1)
            depth.adjust(row["after"], 1)
            snapshot = depth.snapshot()
            if snapshot != previous_depth:
                frame["depth"] = snapshot
                previous_depth = snapshot
        if kind == "Q":
            shares = row["source_shares"]
            if shares < 0:
                raise ValueError(f"Invalid cross quantity in frame {ordinal}")
            bucket["auction_shares"] += shares
            if row["cross_type"] == "O":
                crossings.append(dict(event=frame, depth=previous_depth))
        elif kind in EXEC_TYPES and row["printable"]:
            bucket["continuous_shares"] += row["source_shares"]
        frames.append(frame)

    peaks = {metric: max(buckets, key=lambda bucket: bucket[metric]) for metric in METRICS}
    summary = {
        "event_counts": dict(counts),
        "starting_orders": len(window.opening_orders),
        "totals": {metric: sum(bucket[metric] for bucket in buckets) for metric in METRICS},
        "peak_by_metric": peaks,
        "opening_crosses": crossings,
        "ending_depth": previous_depth,
    }
    return {
        "initial": initial, "events": frames, "seconds": buckets, "summary": summary,
        "start_ns_et": start, "end_ns_et": end,
    }


def render_dashboard(path, tape):
    template = Path(__file__).with_name("opening_replay.html").read_text(encoding="utf-8")
    payload = json.dumps(tape, separators=(",", ":"), ensure_ascii=True).replace("<", r"\u003c")
    path.write_text(template.replace("__ITCH_TAPE__", payload), encoding="utf-8")


def replay(source: MarketSource, args, manifest, start, end):
    if not {"order_depth", "trades", "auction"} <= source.capabilities:
        raise ValueError("The opening replay requires sequenced order depth, trades and auction events")
    window = source.read_window(args.symbol, args.start, args.end, args.output)
    book_events = [row for row in window.events if row["message"] not in CONTROL_MESSAGES]
    a = verify_book(window.opening_orders, book_events, start, end, args.output / "trades.csv")
    result = {"status": a["status"], "source": manifest, "export": window.export_receipt,
              "A": a, "C": shadow(book_events)}
    if a["status"] != "PASS":
        return result
    if any(row["message"] == "B" for row in book_events):
        result["status"] = "UNSUPPORTED"
        result["reason"] = "The window contains a trade break and requires corrected volume"
        return result

    tape = opening_frames(window, start, end)
    tape["source"] = manifest
    tape["schema"] = "nasdaq-opening-replay/1"
    result["summary"] = tape["summary"]
    result["opening_status"] = ("OBSERVED" if tape["summary"]["opening_crosses"]
                                else "NOT_OBSERVED_IN_WINDOW")
    if tape["summary"]["opening_crosses"]:
        cross = tape["summary"]["opening_crosses"][0]["event"]
        result["opening_second"] = tape["seconds"][(cross["event_ns_et"] - start) // NS]
    render_dashboard(args.output / "opening-replay.html", tape)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--source-url", default=SOURCE + "S121025-v50.txt.gz")
    parser.add_argument("--requested-date", default="2025-12-10", type=date.fromisoformat)
    parser.add_argument("--archive-bytes", type=int, help="Compressed file size from the official directory")
    parser.add_argument("--symbol", default="AAPL")
    parser.add_argument("--start", default="09:24:59")
    parser.add_argument("--end", default="09:30:05")
    parser.add_argument("--classes", type=Path, default=Path(".build"))
    parser.add_argument("--java", default="java")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        trade_date = metadata_for_raw(args)
        start, end = time_ns(args.start), time_ns(args.end)
        if end <= start or start % NS or end % NS:
            raise ValueError("Use a positive replay window with whole-second boundaries")
        size = args.raw.stat().st_size
        if args.archive_bytes is not None and size != args.archive_bytes:
            raise ValueError(f"Expected {args.archive_bytes} archive bytes, received {size}")
        args.output.mkdir(parents=True, exist_ok=False)
        manifest = {
            "mode": "historical_itch", "venue": "Nasdaq Stock Market",
            "protocol": "TotalView-ITCH 5.0", "spec": SPEC, "url": args.source_url,
            "date": str(trade_date), "time_zone": "America/New_York", "symbol": args.symbol,
            "window_et": [args.start, args.end], "compressed_bytes": size,
            "sha256": file_hash(args.raw), "verified_scope": "window reached from file start",
        }
        root = Path(__file__).resolve().parents[1]
        if (root / ".git").exists():
            manifest["code"] = git_version(root)
        write_json(args.output / "manifest.json", manifest)
        source = ItchArchive(args.raw, args.classes, args.java)
        try:
            result = replay(source, args, manifest, start, end)
        except ValueError as error:
            result = {"status": "DATA_GAP", "source": manifest, "reason": str(error)}
        write_json(args.output / "report.json", result)
        print(json.dumps({k: result[k] for k in ("status", "opening_second", "reason") if k in result}))
        return int(result["status"] != "PASS")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
