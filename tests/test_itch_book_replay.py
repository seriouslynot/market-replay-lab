import csv
import gzip
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from test_replay import ROOT, directory, number, record
from stock_acceptance import time_ns


class ItchBookReplayTest(unittest.TestCase):
    def fixture(self, root, reference_updates):
        start = time_ns("15:59:59")
        end = time_ns("16:00:00")

        def event(kind, length, locate, stamp, fields=()):
            row = record(kind, length, locate, stamp)
            for offset, size, value in fields:
                number(row, offset, size, value)
            return row

        stock = directory(1, "FIRST", "C")
        test_stock = directory(2, "SECOND", "C")
        test_stock[29] = ord("T")
        rows = [
            event("S", 12, 0, 0, [(11, 1, ord("O"))]), stock, test_stock,
            event("A", 36, 1, start - 2, [(11, 8, 100), (19, 1, ord("B")), (20, 4, 100), (32, 4, 995000)]),
            event("A", 36, 2, start - 1, [(11, 8, 200), (19, 1, ord("S")), (20, 4, 50), (32, 4, 997500)]),
            event("Q", 40, 1, start, [(11, 8, 1000), (27, 4, 997500), (39, 1, ord("C"))]),
            event("E", 31, 1, start + 1, [(11, 8, 100), (19, 4, 70)]),
            event("U", 35, 2, start + 1, [(11, 8, 200), (19, 8, 201), (27, 4, 25), (31, 4, 998000)]),
            event("C", 36, 2, start + 3, [(11, 8, 201), (19, 4, 25), (31, 1, ord("N")), (32, 4, 997500)]),
            event("S", 12, 0, end, [(11, 1, ord("M"))]),
        ]
        archive = root / "tiny.gz"
        with gzip.open(archive, "wb") as raw:
            for row in rows:
                raw.write(len(row).to_bytes(2, "big") + row)

        reference = root / "day-seconds.csv"
        reference.write_text("time_et,frames,book_update_messages,trade_prints\n"
                             f"15:59:59,4,{reference_updates},2\n")
        return archive, reference

    def run_book(self, root, reference_updates):
        archive, reference = self.fixture(root, reference_updates)
        output = root / "result"
        result = subprocess.run(
            [os.getenv("JAVA", "java"), "-cp", os.getenv("REPLAY_CLASSES", str(ROOT / ".build")),
             "ItchBookReplay", str(archive), "15:59:59", "16:00:00", str(reference), str(output)],
            capture_output=True, text=True,
        )
        return result, output

    def test_warms_both_books_and_applies_all_order_changes(self):
        with TemporaryDirectory() as name:
            result, output = self.run_book(Path(name), 3)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((output / "book-summary.json").read_text())
            self.assertEqual(report["integrity"], "PASS")
            self.assertEqual(report["active_book_locates"], 2)
            self.assertEqual(report["production_book_locates"], 1)
            self.assertEqual(report["warmup_book_updates"], 2)
            self.assertEqual(report["initial_orders"], 2)
            self.assertEqual(report["ending_orders"], 1)
            self.assertEqual(report["ending_price_levels"], 1)
            self.assertEqual(report["books_verified"], 2)
            self.assertEqual(report["trade_prints_in_window"], 2)
            self.assertEqual(report["book_updates"], 3)
            with (output / "book-seconds.csv").open() as handle:
                second = next(csv.DictReader(handle))
            self.assertEqual(int(second["book_updates_applied"]) + int(second["backlog_at_second_end"]), 3)

    def test_fails_if_full_day_counts_disagree(self):
        with TemporaryDirectory() as name:
            result, output = self.run_book(Path(name), 2)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Input differs from full-archive counts at 15:59:59", result.stderr)
            self.assertFalse((output / "book-summary.json").exists())
