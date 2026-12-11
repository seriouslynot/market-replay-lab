import csv
import gzip
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from test_replay import ROOT, directory, number, record


class ItchDayTest(unittest.TestCase):
    def archive(self, path, closed=True):
        def frame(kind, size, stamp, entries, locate=1):
            row = record(kind, size, locate, stamp)
            for offset, width, value in entries:
                number(row, offset, width, value)
            return row

        stock = directory(1, "TEST", "C")
        stock[33] = ord("N")
        simulated = directory(2, "FAKE", "O")
        simulated[29] = ord("T")
        rows = [
            frame("S", 12, 0, [(11, 1, ord("O"))], 0), stock, simulated,
            frame("C", 36, 2, [(19, 4, 30), (31, 1, ord("N"))]),
            frame("E", 31, 3, [(19, 4, 5)]),
            frame("P", 44, 4, [(20, 4, 7)], 2),
            frame("Q", 40, 5, [(11, 8, 40), (39, 1, ord("O"))]),
            frame("Q", 40, 6, [(39, 1, ord("O"))]),
            frame("B", 19, 7, []),
        ]
        if closed:
            rows.append(frame("S", 12, 8, [(11, 1, ord("C"))], 0))
        with gzip.open(path, "wb") as raw:
            for row in rows:
                raw.write(len(row).to_bytes(2, "big") + row)

    def test_scan_all_symbols_and_classify_prints(self):
        with TemporaryDirectory() as directory_name:
            root = Path(directory_name)
            archive = root / "synthetic.gz"
            output = root / "result"
            self.archive(archive)
            process = self.run_day(archive, output)
            self.assertEqual(process.returncode, 0, process.stderr)
            report = json.loads((output / "day-summary.json").read_text())
            self.assertEqual(report["counts"], {
                "frames": 10, "trade_prints": 3, "published_shares": 52, "auction_prints": 1,
                "auction_shares": 40, "continuous_shares": 12, "book_update_messages": 2,
                "trade_break_messages": 1, "production_trade_prints": 2, "production_published_shares": 45,
            })
            self.assertEqual(report["traded_locates"], 2)
            self.assertEqual(report["traded_non_test_locates"], 1)
            self.assertEqual(report["traded_common_and_ordinary_non_etp_non_test_locates"], 1)
            with (output / "day-symbols.csv").open() as source:
                self.assertEqual([row["test"] for row in csv.DictReader(source)], ["false", "true"])

    def test_refuses_archive_without_end_of_messages(self):
        with TemporaryDirectory() as directory_name:
            root = Path(directory_name)
            archive = root / "truncated.gz"
            output = root / "result"
            self.archive(archive, closed=False)
            process = self.run_day(archive, output)
            self.assertNotEqual(process.returncode, 0)
            self.assertIn("Archive ended before the End of Messages event", process.stderr)
            self.assertFalse((output / "day-summary.json").exists())

    @staticmethod
    def run_day(archive, output):
        return subprocess.run(
            [os.getenv("JAVA", "java"), "-cp", os.getenv("REPLAY_CLASSES", str(ROOT / ".build")),
             "ItchDay", str(archive), str(output), "--scan-only"],
            capture_output=True, text=True,
        )
