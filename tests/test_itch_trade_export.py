import csv
import gzip
import json
import os
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory
import unittest

from test_replay import ROOT, directory, number, record


class ItchTradeExportTest(unittest.TestCase):
    def fixture(self, root):
        stamp = 100

        def event(kind, length, fields, locate=1):
            nonlocal stamp
            stamp += 1
            row = record(kind, length, locate, stamp)
            for offset, size, value in fields:
                number(row, offset, size, value)
            return row

        def add(ref, quantity, price):
            return event("A", 36, [(11, 8, ref), (19, 1, ord("B")), (20, 4, quantity), (32, 4, price)])

        ref = 2**63 + 11
        rows = [
            event("S", 12, [(11, 1, ord("O"))], 0),
            directory(1, "TEST", "C"),
        ]
        # The directory helper timestamps its frame at 1.
        number(rows[1], 5, 6, stamp + 1)
        stamp += 1
        rows.extend([
            add(ref, 300, 2778500),
            event("E", 31, [(11, 8, ref), (19, 4, 60), (23, 8, 501)]),
            event("C", 36, [(11, 8, ref), (19, 4, 50), (23, 8, 502), (31, 1, ord("N")), (32, 4, 2778000)]),
            event("U", 35, [(11, 8, ref), (19, 8, ref + 1), (27, 4, 200), (31, 4, 2778600)]),
            event("C", 36, [(11, 8, ref + 1), (19, 4, 20), (23, 8, 503), (31, 1, ord("Y")), (32, 4, 2778450)]),
            event("E", 31, [(11, 8, ref + 1), (19, 4, 180), (23, 8, 504)]),
            event("P", 44, [(20, 4, 30), (32, 4, 2778300), (36, 8, 505)]),
            event("Q", 40, [(31, 8, 506), (39, 1, ord("O"))]),
            event("Q", 40, [(11, 8, 1000), (27, 4, 2778800), (31, 8, 507), (39, 1, ord("C"))]),
            event("B", 19, [(11, 8, 501)]),
        ])
        # Grow the hash table and delete a shuffled half of the probe chains.
        ids = list(range(1_000, 3_000))
        rows += [add(order, 4, 2779000 + order) for order in ids]
        random.Random(2025).shuffle(ids)
        rows += [event("D", 19, [(11, 8, order)]) for order in ids[:1000]]
        rows += [event("E", 31, [(11, 8, order), (19, 4, 4), (23, 8, order + 5000)]) for order in ids[1000:]]
        rows.append(event("S", 12, [(11, 1, ord("C"))], 0))
        raw = root / "fixture.gz"
        with gzip.open(raw, "wb") as stream:
            for row in rows:
                stream.write(len(row).to_bytes(2, "big") + row)
        return raw

    def run_export(self, archive, output, *mode):
        return subprocess.run(
            [os.getenv("JAVA", "java"), "-cp", os.getenv("REPLAY_CLASSES", str(ROOT / ".build")),
             "ItchTradeExport", str(archive), str(output), *mode],
            capture_output=True, text=True,
        )

    def test_price_recovery_nonprints_corrections_and_mode_equivalence(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            raw = self.fixture(root)
            baseline = None
            modes = [(mode,) for mode in ("reference", "primitive", "pipeline")]
            modes.append(("sharded", "4"))
            if os.getenv("ITCH_TEST_RAPIDGZIP"):
                modes.append(("rapidgzip", os.environ["ITCH_TEST_RAPIDGZIP"], "2"))
                modes.append(("shardedRapidgzip", os.environ["ITCH_TEST_RAPIDGZIP"], "2", "4"))
            for mode in modes:
                output = root / mode[0]
                result = self.run_export(raw, output, *mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                raw_csv = (output / "trades.csv").read_bytes()
                if baseline is None:
                    baseline = raw_csv
                self.assertEqual(raw_csv, baseline)
                report = json.loads((output / "summary.json").read_text())
                self.assertEqual(report["print_rows"], 1005)
                self.assertEqual(report["published_shares"], 5290)
                self.assertEqual(report["trade_break_rows"], 1)
            with (root / "pipeline" / "trades.csv").open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([(row["message"], row["price_x10000"], row["shares"]) for row in rows[:6]],
                             [("E", "2778500", "60"), ("C", "2778450", "20"), ("E", "2778600", "180"),
                              ("P", "2778300", "30"), ("Q", "2778800", "1000"), ("B", "", "")])
            self.assertEqual(rows[0]["order_ref"], str(2**63 + 11))
            self.assertEqual(rows[4]["cross_type"], "C")
            self.assertEqual(rows[5]["match_number"], "501")
            for row in rows[6:]:
                self.assertEqual(int(row["price_x10000"]), 2779000 + int(row["order_ref"]))

    def test_bad_gzip_checksum_never_publishes_csv(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            raw = self.fixture(root)
            content = bytearray(raw.read_bytes())
            content[-8] ^= 1
            raw.write_bytes(content)
            for mode in (("pipeline",), ("sharded", "4")):
                output = root / mode[0]
                result = self.run_export(raw, output, *mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((output / "trades.csv").exists())
                self.assertFalse((output / "summary.json").exists())

    def test_shards_keep_order_across_batch_boundaries(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            raw = root / "across-batches.gz"

            def write(out, frame):
                out.write(len(frame).to_bytes(2, "big") + frame)

            with gzip.open(raw, "wb") as stream:
                start = record("S", 12, 0, 0)
                start[11] = ord("O")
                write(stream, start)
                for locate, symbol in ((1, "AAA"), (2, "BBB")):
                    write(stream, directory(locate, symbol, "C"))
                    add = record("A", 36, locate, 1)
                    number(add, 11, 8, 102)
                    add[19] = ord("B")
                    number(add, 20, 4, 6)
                    number(add, 32, 4, 30000 + locate)
                    write(stream, add)
                # Force carry handling and recycling four batches, with output on each side of a split.
                pad = (256).to_bytes(2, "big") + record("Z", 256, 0, 1)
                for match in range(6):
                    stream.write(pad * 17000)
                    for locate in (2, 1):
                        execute = record("E", 31, locate, 1)
                        number(execute, 11, 8, 102)
                        number(execute, 19, 4, 1)
                        number(execute, 23, 8, match * 2 + locate)
                        write(stream, execute)
                end = record("S", 12, 0, 2)
                end[11] = ord("C")
                write(stream, end)

            for mode in (("reference",), ("sharded", "4")):
                result = self.run_export(raw, root / mode[0], *mode)
                self.assertEqual(result.returncode, 0, result.stderr)
            expected = (root / "reference" / "trades.csv").read_bytes()
            actual = (root / "sharded" / "trades.csv").read_bytes()
            self.assertEqual(actual, expected)
            with (root / "sharded" / "trades.csv").open() as rows:
                trades = list(csv.DictReader(rows))
            self.assertEqual([row["symbol"] for row in trades], ["BBB", "AAA"] * 6)
            self.assertEqual([int(row["price_x10000"]) for row in trades], [30002, 30001] * 6)
