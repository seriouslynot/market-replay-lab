import csv
import gzip
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

from test_replay import directory, number, record

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from opening_replay import ItchArchive, NS, opening_frames, replay
from stock_acceptance import time_ns


class OpeningReplayTest(unittest.TestCase):
    def setUp(self):
        self.start = time_ns("09:29:59")
        self.end = self.start + 2 * NS

    def source(self, root, include_end=True):
        start = self.start

        def event(kind, length, offset, values, locate=1):
            row = record(kind, length, locate, start + offset)
            if kind == "H":
                row[21:25] = b"    "
            for position, width, value in values:
                number(row, position, width, value)
            return row

        rows = [
            directory(1, "TEST", "C"),
            event("S", 12, -10, [(11, 1, ord("S"))], 0),
            event("H", 25, -9, [(19, 1, ord("T"))]),
            event("A", 36, -8, [(11, 8, 99), (19, 1, ord("S")), (20, 4, 100), (32, 4, 2778500)]),
            event("I", 50, -7, [(11, 8, 40), (19, 8, 35), (27, 1, ord("S")),
                                (44, 4, 2777600), (48, 1, ord("O")), (49, 1, ord(" "))]),
            event("I", 50, 0, [(11, 8, 53), (19, 8, 12), (27, 1, ord("B")),
                               (44, 4, 2777500), (48, 1, ord("O")), (49, 1, ord(" "))]),
            event("S", 12, NS, [(11, 1, ord("Q"))], 0),
            event("C", 36, NS + 1, [(11, 8, 99), (19, 4, 20), (23, 8, 501),
                                    (31, 1, ord("N")), (32, 4, 2777500)]),
            event("Q", 40, NS + 2, [(11, 8, 400), (27, 4, 2777500), (31, 8, 502), (39, 1, ord("O"))]),
            event("Q", 40, NS + 3, [(31, 8, 503), (39, 1, ord("O"))], 2),
            event("E", 31, NS + 4, [(11, 8, 99), (19, 4, 5), (23, 8, 504)]),
            event("H", 25, NS + 5, [(19, 1, ord("H"))]),
            event("H", 25, NS + 6, [(19, 1, ord("T"))]),
            event("Q", 40, NS + 7, [(31, 8, 505), (39, 1, ord("H"))]),
        ]
        if include_end:
            rows.append(event("S", 12, 2 * NS, [(11, 1, ord("M"))], 0))
        raw = root / "fixture.gz"
        with gzip.open(raw, "wb") as target:
            for row in rows:
                target.write(len(row).to_bytes(2, "big") + row)
        return ItchArchive(raw, Path(os.getenv("REPLAY_CLASSES", ROOT / ".build")), os.getenv("JAVA", "java"))

    def test_opening_session_auction_and_book_from_wire_frames(self):
        with tempfile.TemporaryDirectory() as name:
            output = Path(name)
            source = self.source(output)
            window = source.read_window("TEST", "09:29:59", "09:30:01", output)
            self.assertEqual(window.opening_session["trading"]["trading_state"], "T")
            self.assertEqual(window.opening_session["system"]["system_event"], "S")
            self.assertEqual(window.opening_session["imbalance"]["imbalance"]["paired_shares"], 40)
            self.assertIsNone(window.opening_session["opening_cross"])
            tape = opening_frames(window, self.start, self.end)
            self.assertEqual(tape["initial"]["depth"]["asks"], [[2778500, 100, 1]])
            self.assertEqual([row["message"] for row in tape["events"]], list("ISCQEHHQ"))
            self.assertEqual([r["trading_state"] for r in tape["events"] if r["message"] == "H"], ["H", "T"])
            self.assertEqual(tape["events"][0]["imbalance"]["reference_price_x10000"], 2777500)
            cross = tape["summary"]["opening_crosses"][0]
            self.assertEqual(cross["event"]["source_shares"], 400)
            self.assertNotIn("depth", cross["event"])
            self.assertEqual(cross["depth"]["asks"], [[2778500, 80, 1]])
            self.assertEqual(tape["summary"]["ending_depth"]["asks"], [[2778500, 75, 1]])
            self.assertEqual(tape["seconds"][1], {"time_ns_et": self.start + NS,
                                                  "auction_shares": 400, "continuous_shares": 5, "book_updates": 2})
            args = SimpleNamespace(symbol="TEST", start="09:29:59", end="09:30:01", output=output)
            result = replay(source, args, {"symbol": "TEST"}, self.start, self.end)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["opening_status"], "OBSERVED")
            self.assertEqual(result["A"]["counts"]["PASS"], 4)
            with (output / "trades.csv").open() as file:
                rows = list(csv.DictReader(file))
            self.assertEqual((rows[0]["printable"], rows[0]["price_x10000"]), ("False", "2777500"))
            self.assertEqual((rows[1]["cross_type"], rows[1]["shares"]), ("O", "400"))
            self.assertEqual((rows[3]["cross_type"], rows[3]["shares"]), ("H", "0"))
            page = (output / "opening-replay.html").read_text()
            self.assertIn('"match_ref":"502"', page)
            self.assertNotIn("__ITCH_TAPE__", page)

    def test_truncated_opening_window_fails_closed(self):
        with tempfile.TemporaryDirectory() as name:
            output = Path(name)
            source = self.source(output, include_end=False)
            with self.assertRaisesRegex(ValueError, "DATA_GAP.*archive ended"):
                source.read_window("TEST", "09:29:59", "09:30:01", output)
            self.assertFalse((output / "opening-replay.html").exists())
