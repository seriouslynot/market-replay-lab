import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_replay import directory, number, record

ROOT = Path(__file__).resolve().parents[1]
START = (9 * 3600 + 30 * 60) * 1_000_000_000
SECOND = 1_000_000_000


def frame(kind, length, offset, fields, locate=1):
    row = record(kind, length, locate, START + offset)
    for position, width, value in fields:
        number(row, position, width, value)
    return row


def add(ref, offset, price=10_025, shares=10, side="S", kind="A", locate=1):
    return frame(kind, 36 if kind == "A" else 40, offset,
                 [(11, 8, ref), (19, 1, ord(side)), (20, 4, shares), (32, 4, price)], locate)


def execute(ref, offset, shares, match, price=None, locate=1):
    fields = [(11, 8, ref), (19, 4, shares), (23, 8, match)]
    if price is None:
        return frame("E", 31, offset, fields, locate)
    return frame("C", 36, offset, fields + [(31, 1, ord("N")), (32, 4, price)], locate)


@unittest.skipUnless(os.environ.get("ENGINE_JAR"), "Set ENGINE_JAR to test ItchShadow")
class ItchShadowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.java = os.environ.get("JAVA", "java")
        jar = Path(os.environ["ENGINE_JAR"]).resolve()
        subprocess.run([os.environ.get("JAVAC", "javac"), "-cp", str(jar), "-d", temp.name,
                        "src/ItchHistory.java", "src/ItchShadow.java", "src/ItchTradeExport.java",
                        "src/ItchTradeShards.java", "src/ItchBatchPool.java", "src/ItchShadowDay.java", "src/ItchReplayTiming.java",
                        "src/ItchJournalAudit.java", "tests/ItchBatchPoolTest.java"],
                       cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8")
        cls.classpath = os.pathsep.join([temp.name, str(jar)])

    def run_shadow(self, rows, mode="reference", expected_exit=0, bounded=True):
        with tempfile.TemporaryDirectory() as name:
            archive = Path(name) / "fixture.gz"
            output = Path(name) / "output"
            with gzip.open(archive, "wb") as target:
                tape = [directory(1, "TEST", "C"), *rows]
                if bounded:
                    tape.append(frame("S", 12, SECOND, [(11, 1, ord("M"))], 0))
                for row in tape:
                    target.write(len(row).to_bytes(2, "big") + row)
            command = [self.java, "-cp", self.classpath, "ItchShadow", str(archive), "TEST", "09:30:01",
                       str(output), "1", "fixture-engine", mode, "09:30:00"]
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=10)
            self.assertEqual(result.returncode, expected_exit, result.stdout + result.stderr)
            return json.loads((output / "report.json").read_text(encoding="utf-8"))

    def test_real_maker_api_lifecycle_and_equal_price_queue(self):
        rows = [
            add(20, -4, shares=9), add(10, 0, shares=7, kind="F"),
            execute(10, 1, 3, 100),
            frame("X", 23, 2, [(11, 8, 10), (19, 4, 1)]),
            execute(10, 3, 3, 101),
            frame("U", 35, 4, [(11, 8, 20), (19, 8, 30), (27, 4, 8), (31, 4, 10_050)]),
            execute(30, 5, 6, 102),
            frame("D", 19, 6, [(11, 8, 30)]),
            add(40, 7, price=10_000, shares=4, side="B"),
            execute(40, 8, 3, 103),
        ]
        report = self.run_shadow(rows)
        self.assertEqual(report["status"], "PASS")
        counts = report["counts"]
        self.assertEqual((counts["pass"], counts["ioc_commands"], counts["books_matched"]), (4, 4, 1))
        self.assertEqual((counts["priority_level_repairs"], counts["modify_commands"], counts["cancel_commands"]), (1, 1, 4))
        self.assertIsNone(report["first_difference"])

        feed = self.run_shadow(rows, mode="feed", expected_exit=1)
        self.assertEqual(feed["status"], "MISMATCH")
        difference = feed["first_difference"]
        self.assertEqual((difference["expected"]["maker_ref"], difference["actual_first_trades"][0]["maker_ref"]),
                         ("10", "20"))

    def test_price_is_held_out_of_the_ioc(self):
        report = self.run_shadow([add(1, -2, price=10_000), add(2, -1, price=10_001), execute(2, 1, 3, 100)],
                                 expected_exit=1)
        first = report["first_difference"]
        self.assertEqual(first["expected"]["price_x10000"], 10_001)
        self.assertEqual(first["actual_first_trades"][0]["price_x10000"], 10_000)
        self.assertGreater(first["taker"]["limit_x10000"], 10_001)

    def test_cross_and_hidden_print_exclusions_and_shared_match_reference(self):
        rows = [
            add(1, -2), add(2, -1, side="B"),
            execute(1, 0, 7, 100), execute(2, 0, 7, 100, price=10_020),
            frame("Q", 40, 1, [(11, 8, 7), (27, 4, 10_020), (31, 8, 101), (39, 1, ord("O"))]),
            frame("D", 19, 2, [(11, 8, 2)]),
            execute(1, 3, 2, 102),
            frame("P", 44, 4, [(20, 4, 5), (32, 4, 10_020), (36, 8, 103)]),
            frame("B", 19, 5, [(11, 8, 103)]),
        ]
        report = self.run_shadow(rows)
        counts = report["counts"]
        self.assertEqual(report["displayed_execution_coverage"], {"compared": 1, "total": 3})
        for key in ("pass", "crossed_book", "non_printable_c", "opening_cross", "non_displayed_p", "broken_b"):
            self.assertEqual(counts[key], 1, key)

    def test_engine_limits_and_zero_comparisons(self):
        report = self.run_shadow([add(1, -2, shares=1_000_001), add(2, 0, price=11_000), execute(2, 1, 1, 100)],
                                 expected_exit=2)
        self.assertEqual(report["status"], "INSUFFICIENT_OBSERVABILITY")
        self.assertEqual(report["counts"]["engine_limit"], 1)
        self.assertEqual(report["counts"]["ioc_commands"], 0)

    def test_data_gap_and_repeated_execution_cannot_pass(self):
        rows = [add(1, -1), execute(1, 0, 1, 100)]
        duplicate = self.run_shadow([*rows, execute(1, 1, 1, 100)], expected_exit=2)
        self.assertEqual(duplicate["status"], "DATA_GAP")
        self.assertEqual(duplicate["failure"]["reason"], "Duplicate execution record")
        missing = self.run_shadow([*rows, execute(2, 1, 1, 101)], expected_exit=2)
        self.assertIn("Missing displayed order 2", missing["failure"]["reason"])
        truncated = self.run_shadow(rows, expected_exit=2, bounded=False)
        self.assertEqual(truncated["status"], "DATA_GAP")
        self.assertIn("exclusive boundary", truncated["failure"]["reason"])


    def run_day(self, rows, workers, expected_exit=0, end=True, optimized=False, paced=False, funded=False, shared=0):
        with tempfile.TemporaryDirectory() as name:
            archive = Path(name) / "day.gz"
            output = Path(name) / "output"
            begin = record("S", 12, 0, 0)
            begin[11] = ord("O")
            with gzip.open(archive, "wb") as target:
                tape = [begin, directory(1, "FIRST", "C"), directory(2, "SECOND", "C"), *rows]
                if end:
                    tape.append(frame("S", 12, SECOND, [(11, 1, ord("C"))], 0))
                for row in tape:
                    target.write(len(row).to_bytes(2, "big") + row)
            options = ["-Ditch.shadow.journalBatch=3"] if funded else []
            if optimized:
                weights = Path(name) / "day-symbols.csv"
                weights.write_text("stock_locate,symbol,issue_class,etp,test,trade_prints,published_shares\n"
                                   "1,FIRST,C,false,false,300,1000\n2,SECOND,C,false,false,200,500\n",
                                   encoding="utf-8")
                options = ["-Ditch.shadow.adaptiveCache=true", "-Ditch.shadow.weightFile=" + str(weights)]
            options.append(f"-Ditch.shadow.sharedBatches={shared}")
            command = [self.java, *options, "-cp", self.classpath, "ItchShadowDay", str(archive), str(output),
                       "fixture-engine", str(workers), "3"]
            if paced:
                command.insert(1, "-Ditch.shadow.startEt=09:30:00")
                command.extend(["native", "1", "09:30:01"])
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=10)
            self.assertEqual(result.returncode, expected_exit, result.stdout + result.stderr)
            report = json.loads((output / "report.json").read_text(encoding="utf-8"))
            if funded:
                for index, worker in enumerate(report["workers"]):
                    path = output / f"worker-{index}.journal"
                    count = worker["journal"]["records"]
                    self.assertEqual(worker["journal"]["forces"], (count + 2) // 3)
                    audit = [self.java, "-cp", self.classpath, "ItchJournalAudit", str(path), str(count), "FIRST"]
                    check = subprocess.run(audit, text=True, capture_output=True, timeout=10)
                    self.assertEqual(check.returncode, 0, check.stderr)
                    if count:
                        data = path.read_bytes()
                        path.write_bytes(data.replace(b"itch-maker", b"itch-makeX", 1))
                        broken = subprocess.run(audit, text=True, capture_output=True, timeout=10)
                        self.assertNotEqual(broken.returncode, 0)
                        self.assertIn("CRC mismatch", broken.stderr)
            return report

    def test_funded_day_carries_settlement_across_crossed_book_and_forces_tail(self):
        rows = [add(1, 0), execute(1, 1, 3, 101), add(2, 2, side="B"),
                frame("D", 19, 3, [(11, 8, 2)]), execute(1, 4, 7, 102),
                add(3, 5, locate=2), execute(3, 6, 2, 103, locate=2)]
        report = self.run_day(rows, 2, funded=True)
        self.assertEqual(report["counts"]["pass"], 3)
        self.assertEqual(report["counts"]["books_matched"], 2)
        self.assertEqual(sum(worker["journal"]["postings"] for worker in report["workers"]), 36)

    def test_paced_window_seeds_from_wire_and_excludes_warmup_from_metrics(self):
        report = self.run_day([add(1, -1), add(2, -1, locate=2), execute(1, 0, 2, 601),
                               execute(2, 500_000_000, 4, 602, locate=2)], 3, paced=True)
        self.assertEqual(report["warmup_book_updates"], 2)
        self.assertEqual(report["source_book_updates"], 2)
        self.assertEqual(report["counts"]["pass"], 2)
        self.assertEqual(report["counts"]["place_commands"], 0)
        timing = report["market_1x"]
        self.assertEqual(timing["initial_visible_orders"], 2)
        self.assertEqual(timing["scheduled_book_updates"], 2)
        self.assertEqual(timing["completed_book_updates"], 2)
        self.assertEqual(timing["backlog_at_window_end"], 0)
        self.assertEqual(timing["drain_after_window_ns"], 0)

    def test_quota_backpressure_and_cross_worker_release(self):
        subprocess.run([self.java, "-cp", self.classpath, "ItchBatchPoolTest"], check=True, timeout=10)

    def test_shared_batches_preserve_order_and_final_drain(self):
        rows = [add(2, 0, locate=2)]
        for n in range(12400):
            rows.append(add(n + 100, 2*n+1))
            rows.append(frame("D", 19, 2*n+2, [(11, 8, n + 100)]))
        rows.extend([add(4, 25000), execute(4, 25001, 10, 111), execute(2, 25002, 10, 112, locate=2)])
        original = self.run_day(rows, 2)
        shared = self.run_day(rows, 2, shared=2)
        self.assertEqual(original["counts"], shared["counts"])
        self.assertEqual(shared["shared_batch_capacity"], 2)
        self.assertLessEqual(shared["shared_batch_peak"], 2)
        self.assertEqual(shared["counts"]["pass"], 2)

    def test_all_symbols_run_agrees_across_workers_and_batch_boundaries(self):
        rows = [add(2, 0, locate=2)]
        for n in range(2050):
            rows.append(add(100 + n, 2 * n + 1))
            rows.append(frame("D", 19, 2 * n + 2, [(11, 8, 100 + n)]))
        rows.extend([add(4, 4102), execute(4, 4103, 10, 111), execute(2, 4104, 10, 112, locate=2)])
        single = self.run_day(rows, 1)
        sharded = self.run_day(rows, 3)
        self.assertEqual(single["counts"], sharded["counts"])
        self.assertEqual(sharded["full_file_verified"], 1)
        self.assertEqual(sharded["source_book_updates"], len(rows))
        self.assertEqual(sharded["counts"]["pass"], 2)
        self.assertEqual(sharded["counts"]["books_matched"], 2)
        self.assertGreater(sharded["counts"]["terminal_cache_evictions"], 0)
        self.assertEqual(sharded["counts"]["rebuilds"], 0)
        self.assertEqual(sum(bool(worker["book_updates"]) for worker in sharded["workers"]), 2)
        optimized = self.run_day(rows, 3, optimized=True)
        self.assertEqual(optimized["source_book_updates"], len(rows))
        self.assertEqual(optimized["displayed_execution_coverage"], sharded["displayed_execution_coverage"])
        self.assertEqual(optimized["counts"]["books_matched"], 2)
        self.assertEqual(optimized["counts"]["pass"], 2)
        self.assertEqual(optimized["partition_weight_file"], "day-symbols.csv")

    def test_optimized_queue_repairs_keep_unaffected_prefix(self):
        rows = [add(10, 0), add(30, 1), add(20, 2), execute(10, 3, 3, 111),
                execute(10, 4, 7, 112), execute(20, 5, 10, 113), execute(30, 6, 10, 114)]
        report = self.run_day(rows, 3, optimized=True)
        self.assertEqual(report["counts"]["pass"], 4)
        self.assertEqual(report["counts"]["priority_level_repairs"], 1)
        # Moving order 30 behind 20 preserves both 10 and 20 in the existing queue.
        self.assertEqual(report["counts"]["cancel_commands"], 1)

    def test_all_symbols_quarantine_retains_source_coverage_and_other_results(self):
        rows = [add(1, 0), add(2, 1, locate=2), execute(1, 2, 1, 100), execute(1, 3, 1, 100),
                execute(1, 4, 1, 101), execute(2, 5, 1, 102, locate=2)]
        report = self.run_day(rows, 3, expected_exit=2)
        self.assertEqual(report["status"], "DATA_GAP")
        self.assertEqual(report["full_file_verified"], 1)
        self.assertEqual(report["counts"]["data_gap_books"], 1)
        self.assertEqual(report["counts"]["quarantined_updates"], 1)
        self.assertEqual(report["counts"]["pass"], 2)
        self.assertEqual(report["displayed_execution_coverage"], {"compared": 2, "total": 4})
        self.assertEqual(report["first_symbol_failure"]["symbol"], "FIRST")

        truncated = self.run_day(rows[:3], 3, expected_exit=2, end=False)
        self.assertEqual(truncated["full_file_verified"], 0)
        self.assertIn("Missing End of Messages", truncated["archive_or_worker_failure"])


if __name__ == "__main__":
    unittest.main()
