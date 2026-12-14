import csv
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_replay import directory
from test_shadow import SECOND, add, execute, frame

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("ENGINE_JAR"), "Set ENGINE_JAR to test the funded replay")
class ItchLedgerReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        jar = str(Path(os.environ["ENGINE_JAR"]).resolve())
        subprocess.run([os.environ.get("JAVAC", "javac"), "-encoding", "UTF-8", "-cp", jar, "-d", temp.name,
                        "src/ItchHistory.java", "src/ItchShadow.java", "src/ItchLedgerReplay.java"],
                       cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8")
        cls.command = [os.environ.get("JAVA", "java"), "-cp", os.pathsep.join([temp.name, jar]), "ItchLedgerReplay"]

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.plan = self.work / "plan"
        self.archive = self.work / "fixture.gz"
        tape = [directory(1, "TEST", "C"), frame("H", 25, -6, [(19, 1, ord("T"))]),
                add(20, -4, shares=10), add(40, -3, price=10_000, shares=5, side="B"),
                frame("X", 23, 0, [(11, 8, 20), (19, 4, 1)]), execute(20, 1, 3, 100),
                execute(40, 2, 2, 101), frame("D", 19, 3, [(11, 8, 20)]),
                frame("S", 12, SECOND, [(11, 1, ord("M"))], 0)]
        with gzip.open(self.archive, "wb") as target:
            for row in tape:
                target.write(len(row).to_bytes(2, "big") + row)
        self.invoke("plan", self.archive, "TEST", "2025-12-10", "09:30:00", "09:30:01", self.plan, "fixture")

    def invoke(self, *args, exit_code=0):
        result = subprocess.run([*self.command, *map(str, args)], capture_output=True, text=True,
                                encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, exit_code, result.stdout + result.stderr)
        return result

    @staticmethod
    def report(path):
        return json.loads((path / "report.json").read_text(encoding="utf-8"))

    def prepared(self, name):
        path = self.work / name
        path.mkdir()
        shutil.copyfile(self.work / "seed" / "trading.journal", path / "trading.journal")
        return path

    def test_real_core_journal_policies_risk_and_restart(self):
        manifest = json.loads((self.plan / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["source_counts"]["pass"], 2)
        self.invoke("run", self.plan, self.work / "seed", "GROUP", 32, "seed")
        group, each = self.prepared("group"), self.prepared("each")
        self.invoke("run", self.plan, group, "GROUP", 32, "all")
        self.invoke("run", self.plan, each, "EVERY_RECORD", 1, "all")
        group_report, each_report = self.report(group), self.report(each)
        self.assertEqual(group_report["force_count"], 1)
        self.assertEqual(each_report["force_count"], each_report["applied_records"])
        self.assertEqual((group / "trading.journal").read_bytes(), (each / "trading.journal").read_bytes())
        maker = next(a for a in group_report["accounts"] if a["account"] == "itch-maker")
        initial = next(a for a in manifest["funding"] if a["account"] == "itch-maker")
        self.assertEqual(maker["frozen_cash_x10000"], 30_000)
        self.assertEqual(maker["frozen_shares"], 0)
        self.assertEqual(maker["available_cash_x10000"], initial["cash_x10000"] + 10_075 - 30_000)
        self.assertEqual(maker["available_shares"], initial["shares"] - 1)
        self.invoke("risk", self.plan, self.work / "risk")
        self.assertEqual({row["reason"] for row in self.report(self.work / "risk")["rejections"]},
                         {"可用持仓不足", "可用资金不足"})
        self.invoke("run", self.plan, group, "GROUP", 32, "all")
        replayed = self.report(group)
        self.assertEqual(replayed["applied_records"], 0)
        for key in ("accounts", "ending_book_sha256", "postings_sha256"):
            self.assertEqual(group_report[key], replayed[key])

    def test_restart_survives_both_commit_boundaries_and_partial_tail(self):
        self.invoke("run", self.plan, self.work / "seed", "GROUP", 32, "seed")
        expected = self.prepared("expected")
        self.invoke("run", self.plan, expected, "GROUP", 32, "all")
        with (self.plan / "source-commands.csv").open(encoding="utf-8") as rows:
            first_execution = next(row for row in csv.DictReader(rows) if row["source_message"] == "E")
        seq = int(first_execution["journal_sequence"])
        seed_size = self.report(self.work / "seed")["journal_records"]
        for fault in ("before", "after"):
            with self.subTest(fault=fault):
                path = self.prepared(fault)
                self.invoke("run", self.plan, path, "GROUP", 2, "all", f"{fault}:{seq}", exit_code=77)
                self.assertFalse((path / "report.json").exists())
                with (path / "trading.journal").open("ab") as journal:
                    journal.write(b"incomplete journal tail")
                self.invoke("run", self.plan, path, "GROUP", 2, "all")
                report = self.report(path)
                self.assertEqual(report["discarded_tail_lines"], 1)
                self.assertEqual(report["recovered_prefix_records"], seed_size if fault == "before" else seq)
                self.assertEqual((path / "trading.journal").read_bytes(), (expected / "trading.journal").read_bytes())
                self.assertEqual(report["postings_sha256"], self.report(expected)["postings_sha256"])
