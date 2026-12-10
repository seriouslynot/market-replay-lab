"""Export the verified source clock and symbol routing for the Java timing workload."""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from alpaca_iex import NS, timestamp_ns
from stock_acceptance import file_hash, write_json


def export(tape, report_path, cohort_path, output):
    report = json.loads(report_path.read_text(encoding="utf-8"))
    cohort = json.loads(cohort_path.read_text(encoding="utf-8"))
    raw_digest = file_hash(tape)
    if report["status"] != "PASS" or raw_digest != report["tapeSha256"]:
        raise ValueError("Expected the verified result of a completed Nasdaq capture")
    start = timestamp_ns(report["startUtc"])
    duration = timestamp_ns(report["endExclusiveUtc"]) - start
    symbols = {symbol: index for index, symbol in enumerate(sorted(cohort["symbols"]))}
    counts = Counter()
    seconds = Counter()
    previous = -1
    with gzip.open(tape, "rt", encoding="utf-8") as source, output.open("x", encoding="utf-8", newline="\n") as out:
        out.write(f"{duration}\n" + "\t".join(symbols) + "\n")
        for line in source:
            row = json.loads(line)
            offset = row["time_ns"] - start
            symbol = row["symbol"]
            if not previous <= offset < duration or symbol not in symbols or row["event"] != "trade":
                raise ValueError("Invalid event timestamp, symbol or event type")
            previous = offset
            counts[symbol] += 1
            seconds[offset // NS] += 1
            out.write(f"{offset}\t{symbols[symbol]}\n")
    if not counts or sum(counts.values()) != report["trades"] or len(counts) != report["activeSymbols"]:
        raise ValueError("Replay schedule totals differ from the capture report")
    peak = max(seconds, key=seconds.get)
    return {"events": sum(counts.values()), "symbols": len(symbols), "active_symbols": len(counts),
            "max_events_per_symbol": max(counts.values()), "duration_ns": duration,
            "source_tape_sha256": raw_digest, "schedule_sha256": file_hash(output),
            "peak_second": peak, "peak_second_events": seconds[peak], "source_date": report["dataDate"],
            "source_start_utc": report["startUtc"], "source_end_exclusive_utc": report["endExclusiveUtc"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("tape", "report", "cohort", "output", "metadata"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    write_json(args.metadata, export(args.tape, args.report, args.cohort, args.output))
