"""Check observed Coinbase fills against isolated Java matching cases anchored to a venue snapshot."""
import argparse
from collections import Counter
import csv
from decimal import Decimal
import json
from pathlib import Path
import subprocess


def units(text, multiplier):
    value = Decimal(text) * multiplier
    if value <= 0 or int(value) != value:
        raise ValueError(f"Value outside supported units {text}")
    return int(value)


def price(text):
    return units(text, 100)


def size(text):
    return units(text, 100_000_000)


def prepare(path):
    with path.open() as source:
        entries = (json.loads(line) for line in source)
        snapshot = next(entries)
        if snapshot["kind"] != "snapshot":
            raise ValueError("Expected a Level 3 snapshot as the first record")
        state = snapshot["data"]
        makers = {row[2]: (side, row[0], row[1])
                  for side, key in (("BUY", "bids"), ("SELL", "asks"))
                  for row in state[key]}
        cases = {}
        counts = Counter()
        seen = set()
        completion = None
        first = last = None
        for entry in entries:
            if completion is not None:
                raise ValueError("Unexpected data after the capture completed")
            if entry["kind"] == "complete":
                completion = entry["data"]
                continue
            if entry["kind"] != "match":
                raise ValueError("Unexpected capture record")
            trade = entry["data"]
            counts["received_matches"] += 1
            first = first or trade["time"]
            last = trade["time"]
            if trade["sequence"] <= state["sequence"]:
                counts["at_or_before_snapshot"] += 1
                continue
            trade_id = str(trade["trade_id"])
            if trade_id in seen:
                counts["duplicate_trades"] += 1
                continue
            seen.add(trade_id)
            hit = makers.get(trade["maker_order_id"])
            if hit is None:
                counts["maker_missing_from_snapshot"] += 1
                continue
            side, limit, remaining = hit
            try:
                take = size(trade["size"])
                amount = size(remaining)
                limit_int = price(limit)
                actual_price = price(trade["price"])
            except ValueError:
                counts["unsupported_precision"] += 1
                continue
            if take > amount:
                counts["snapshot_size_insufficient"] += 1
                continue
            if take == amount:
                del makers[trade["maker_order_id"]]
            else:
                makers[trade["maker_order_id"]] = (side, limit, str(Decimal(amount - take) / 100_000_000))
            cases[trade_id] = ((side, limit_int, amount, take), (trade["side"].upper(), actual_price, take), trade["time"])
    if completion is None or completion["matches"] != counts["received_matches"]:
        raise ValueError("Incomplete Coinbase capture")
    return cases, counts, state, completion, first, last


def verify(capture, target, directory, engine_revision):
    cases, counts, state, completion, first, last = prepare(capture)
    inputs = "".join("\t".join(map(str, (key, *values[0]))) + "\n" for key, values in cases.items())
    run = subprocess.run(target, input=inputs, text=True, capture_output=True, check=True, timeout=60)
    directory.mkdir(parents=True, exist_ok=True)
    notes = []
    seen = set()
    for row in run.stdout.splitlines():
        key, *actual = row.split("\t")
        if key not in cases or key in seen:
            raise ValueError(f"Target returned an unexpected case ID {key}")
        seen.add(key)
        inputs, expected, timestamp = cases[key]
        if actual == ["UNSUPPORTED"]:
            counts["unsupported_engine_limits"] += 1
            continue
        expected_text = list(map(str, expected))
        matched = actual == expected_text
        counts["compared"] += 1
        counts["equal" if matched else "different"] += 1
        notes.append([key, timestamp, *inputs, *expected_text, "/".join(actual), matched])
    if seen != set(cases):
        raise ValueError("Target did not return one outcome per scenario")
    with (directory / "comparisons.csv").open("w", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["trade_id", "venue_time", "snapshot_maker_side", "snapshot_price_cents",
                         "snapshot_remaining_sats", "synthetic_taker_sats", "venue_maker_side",
                         "venue_price_cents", "venue_size_sats", "target_side_price_size", "equal"])
        writer.writerows(notes)
    summary = {
        "source": "Coinbase Exchange public matches + pre-window Level 3 REST snapshot",
        "product": completion["product"], "capture_seconds": completion["duration_seconds"],
        "start_trade_utc": first, "last_trade_utc": last, "snapshot_sequence": state["sequence"],
        "snapshot_orders": len(state["asks"]) + len(state["bids"]), "engine_revision": engine_revision,
        "counts": {key: counts[key] for key in (
            "received_matches", "at_or_before_snapshot", "duplicate_trades", "maker_missing_from_snapshot",
            "unsupported_precision", "snapshot_size_insufficient", "unsupported_engine_limits",
            "compared", "equal", "different")},
    }
    (directory / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0 if counts["compared"] and not counts["different"] else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--engine-revision", required=True)
    parser.add_argument("--target", nargs=argparse.REMAINDER, required=True)
    args = parser.parse_args()
    raise SystemExit(verify(args.capture, args.target, args.output, args.engine_revision))
