import csv
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from coinbase_verify import prepare


def number(row, start, width, value):
    row[start:start + width] = value.to_bytes(width, "big")


def record(kind, length, locate, time):
    row = bytearray(length)
    row[0] = ord(kind)
    number(row, 1, 2, locate)
    number(row, 5, 6, time)
    return row


def directory(locate, symbol, classification):
    row = record("R", 39, locate, 1)
    row[11:19] = symbol.encode().ljust(8)
    row[26] = ord(classification)
    row[29] = ord("P")
    row[33] = ord("N")
    return row


class MarketReplayTest(unittest.TestCase):
    def test_print_volume_cohort_and_one_second_replay(self):
        start = (9 * 3600 + 30 * 60) * 1_000_000_000
        add = record("A", 36, 1, start - 1)
        number(add, 11, 8, 902)
        add[19] = ord("S")
        number(add, 20, 4, 100)
        number(add, 32, 4, 123_400)
        execute = record("E", 31, 1, start + 10_000_000)
        number(execute, 11, 8, 902)
        number(execute, 19, 4, 30)
        non_print = record("C", 36, 1, start + 20_000_000)
        number(non_print, 11, 8, 902)
        number(non_print, 19, 4, 8)
        non_print[31] = ord("N")
        cross = record("Q", 40, 1, start + 30_000_000)
        number(cross, 11, 8, 400)
        other = record("P", 44, 2, start + 40_000_000)
        number(other, 20, 4, 500)
        end = record("S", 12, 0, start + 1_000_000_000)
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            archive = path / "sample.gz"
            with gzip.open(archive, "wb") as stream:
                for row in (directory(1, "TEST", "C"), directory(2, "EXCLUDED", "Q"),
                            add, execute, non_print, cross, other, end):
                    stream.write(len(row).to_bytes(2, "big") + row)
            java = os.environ.get("JAVA", "java")
            classes = os.environ.get("REPLAY_CLASSES", str(ROOT / ".build"))
            subprocess.run([java, "-cp", classes, "ItchHistory", str(archive), name, "09:30:00",
                            "09:30:01", "1", "1000"], check=True, capture_output=True, text=True)
            with (path / "activity.csv").open() as data:
                row = next(csv.DictReader(data))
            self.assertEqual((row["reported_shares"], row["cross_shares"], row["trade_prints"],
                              row["book_updates"], row["active_book_symbols"]), ("430", "400", "2", "2", "1"))
            result = path / "peak.csv"
            subprocess.run([java, "-cp", classes, "ItchPeak", str(archive), str(path / "symbols.csv"),
                            "09:30:00", "1000", str(result)], check=True, capture_output=True, text=True)
            with result.open() as data:
                row = next(csv.DictReader(data))
            self.assertEqual((row["planned"], row["active_symbols"], row["book_invariants"]), ("2", "1", "pass"))

    def test_live_comparison_uses_snapshot_price_and_holds_out_trade_price(self):
        book = {"sequence": 100, "asks": [["101.25", "0.001", "maker"]], "bids": []}
        first = {"sequence": 101, "trade_id": 1, "maker_order_id": "maker", "side": "sell",
                 "price": "101.30", "size": "0.0003", "time": "2026-12-09T06:00:00Z"}
        entries = [{"kind": "snapshot", "data": book}, {"kind": "match", "data": first},
                   {"kind": "match", "data": first},
                   {"kind": "complete", "data": {"product": "BTC-USD", "duration_seconds": 1, "matches": 2}}]
        with tempfile.TemporaryDirectory() as name:
            capture = Path(name) / "capture.jsonl"
            capture.write_text("".join(json.dumps(item) + "\n" for item in entries))
            cases, counts, *_ = prepare(capture)
        self.assertEqual(cases["1"][0], ("SELL", 10125, 100000, 30000))
        self.assertEqual(cases["1"][1], ("SELL", 10130, 30000))
        self.assertEqual(counts["duplicate_trades"], 1)


if __name__ == "__main__":
    unittest.main()
