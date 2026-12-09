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
from stock_acceptance import load_opening, verify_book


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

    def test_itch_stock_tape_matches_fixed_price_and_order_expectations(self):
        start = (9 * 3600 + 31 * 60) * 1_000_000_000
        add = record("A", 36, 1, start - 1)
        add[19] = ord("S")
        for position, width, value in [(11, 8, 902), (20, 4, 100), (32, 4, 123400)]:
            number(add, position, width, value)

        def event(kind, length, offset, fields):
            row = record(kind, length, 1, start + offset)
            for position, width, value in fields:
                number(row, position, width, value)
            return row

        tape = [directory(1, "TEST", "C"), add,
                event("E", 31, 1000, [(11, 8, 902), (19, 4, 30), (23, 8, 41)]),
                event("X", 23, 2000, [(11, 8, 902), (19, 4, 8)]),
                event("U", 35, 3000, [(11, 8, 902), (19, 8, 903), (27, 4, 90), (31, 4, 124900)]),
                event("C", 36, 4000, [(11, 8, 903), (19, 4, 10), (23, 8, 42),
                                     (31, 1, ord("Y")), (32, 4, 124950)]),
                event("D", 19, 5000, [(11, 8, 903)]),
                event("P", 44, 6000, [(20, 4, 3), (32, 4, 234567), (36, 8, 43)]),
                event("Q", 40, 7000, [(11, 8, 432), (27, 4, 123999), (31, 8, 44), (39, 1, ord("O"))]),
                event("B", 19, 8000, [(11, 8, 43)]),
                record("S", 12, 0, start + 1_000_000_000)]
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            archive = root / "stock.gz"
            with gzip.open(archive, "wb") as source:
                for row in tape:
                    source.write(len(row).to_bytes(2, "big") + row)
            java = os.environ.get("JAVA", "java")
            classes = os.environ.get("REPLAY_CLASSES", str(ROOT / ".build"))
            command = [java, "-cp", classes, "ItchWindow", str(archive), name,
                       "TEST", "09:31:00", "09:31:01"]
            subprocess.run(command, check=True, capture_output=True, text=True)
            events = [json.loads(row) for row in (root / "events.jsonl").read_text().splitlines()]
            self.assertEqual([events[i]["trade_price_x10000"] for i in (0, 3, 5, 6)],
                             [123400, 124950, 234567, 123999])
            self.assertEqual([events[i]["after"]["remaining_shares"] for i in (0, 1, 2, 3)],
                             [70, 62, 90, 80])
            self.assertEqual(events[2]["replacement_ref"], "903")
            self.assertIsNone(events[5]["order_ref"])
            self.assertIsNone(events[5]["transport_sequence"])
            self.assertIsNone(events[5]["receive_ns_utc"])
            opening = load_opening(root / "opening.tsv")
            outcome = verify_book(opening, events, start, start + 1_000_000_000, root / "trades.csv")
            self.assertEqual(outcome["status"], "PASS")
            self.assertEqual(outcome["counts"]["PASS"], 7)
            self.assertEqual(outcome["counts"]["UNSUPPORTED"], 1)
            events[0]["after"]["remaining_shares"] = 999
            outcome = verify_book(opening, events, start, start + 1_000_000_000, root / "trades.csv")
            self.assertEqual(outcome["status"], "MISMATCH")
            self.assertEqual(outcome["first_difference"]["source_event"]["file_ordinal"], 3)
            self.assertEqual(outcome["first_difference"]["expected"]["remaining_shares"], 70)
            with gzip.open(archive, "wb") as source:
                for row in tape[:-1]:
                    source.write(len(row).to_bytes(2, "big") + row)
            failed = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("DATA_GAP", failed.stderr)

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
