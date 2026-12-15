"""Synthetic boundary checks for the three fixed-window scheduling policies."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_replay import ROOT, directory
from test_shadow import SECOND, add, execute
from check_worker_trials import verify


def tape(path, rows):
    with path.open("wb") as output:
        for row in rows:
            output.write(len(row).to_bytes(2, "big") + row)


@unittest.skipUnless(os.environ.get("ENGINE_JAR"), "Set ENGINE_JAR for funded scheduling checks")
class WorkerTrialTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="synthetic-worker-test-")
        cls.addClassCleanup(temp.cleanup)
        cls.tmp = Path(temp.name)
        jar = Path(os.environ["ENGINE_JAR"]).resolve()
        cls.cp = os.pathsep.join([str(cls.tmp), str(jar)])
        sources = ("ItchHistory", "ItchShadow", "ItchTradeExport", "ItchTradeShards",
                   "ItchWindowCache", "ItchBatchPool", "ItchWorkerTrial")
        subprocess.run([os.environ.get("JAVAC", "javac"), "-cp", str(jar), "-d", str(cls.tmp),
                        *(str(ROOT / "src" / (name + ".java")) for name in sources)], check=True)
        cls.routes = cls.tmp / "routes.csv"
        # Stub out the full-day scan in this fixture. Only the scheduling path is under test.
        (cls.tmp / "complete").write_text("846781990")
        (cls.tmp / "index.csv").write_text("header\nopen,09:30,30,1,10,14,3\n")
        with cls.routes.open("w") as out:
            out.write("symbol,original,candidate\n")
            for i in range(1, 12115):
                out.write(f"T{i},{i % 8},{(i + (i <= 8)) % 8}\n")
        tape(cls.tmp / "open.seed", [directory(i, f"T{i}", "C") for i in range(1, 12115)]
             + [add(10, -31 * SECOND, shares=12)])
        cls.rows = [execute(10, -1, 1, 100), execute(10, 0, 3, 101),
                    execute(10, 300 * SECOND - 1, 2, 102), execute(10, 300 * SECOND, 6, 103)]

    def trial(self, policy, dest):
        return subprocess.run([os.environ.get("JAVA", "java"), "-Xmx2g", "-cp", self.cp,
                               "ItchWorkerTrial", str(self.tmp), str(self.routes), str(dest), "0", policy],
                              text=True, capture_output=True, timeout=90)

    def test_partial_fill_before_during_and_after_transfer(self):
        tape(self.tmp / "open.frames", self.rows)
        hashes = []
        for policy in ("ORIGINAL", "STATIC", "RESERVE"):
            dest = self.tmp / policy
            result = self.trial(policy, dest)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = verify(dest, "open", policy, 3)
            self.assertEqual(data["warm_updates"], 1)
            self.assertEqual(data["timed"]["pass"], 3)
            if policy == "RESERVE":
                self.assertEqual(data["workers"][-1]["frames"], 2)
                self.assertEqual([t["next_source_ordinal"] for t in data["transfers"]], [11, 13])
            hashes.append([hashlib.sha256((dest / f"lane-{i}.journal").read_bytes()).hexdigest()
                           for i in range(16)])
        self.assertEqual(hashes[0], hashes[1])
        self.assertEqual(hashes[0], hashes[2])

    def test_incomplete_tail_cannot_pass(self):
        tape(self.tmp / "open.frames", self.rows[:-1])
        dest = self.tmp / "truncated"
        result = self.trial("RESERVE", dest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Incomplete measurement", result.stderr)
        self.assertFalse((dest / "report.json").exists())
