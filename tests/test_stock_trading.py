from contextlib import nullcontext
from decimal import Decimal
from io import BytesIO
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from stock_acceptance import TradingEndpoint, run_trading


START = 34200000000000
EVENT = {"fixture": "SYNTHETIC_TEST_FIXTURE_NOT_REAL_ITCH", "message": "A",
         "event_ns_et": START, "file_ordinal": 1, "source_price_x10000": 100000,
         "source_shares": 3}


def options(output, jar=None):
    return SimpleNamespace(java=os.environ.get("JAVA", "java"), boot_jar=jar,
                           output=output, symbol="AAPL", scenarios=1, speed=Decimal(1))


class StockTradingTest(unittest.TestCase):
    def test_bad_info_body_reports_data_gap_and_retains_exact_response(self):
        for body, error_type in ((b"{}", "UnexpectedShape"), (b"{broken", "JSONDecodeError")):
            with self.subTest(error_type=error_type), TemporaryDirectory() as directory:
                output = Path(directory)
                endpoint = TradingEndpoint(1, output, "app-first")
                with patch("stock_acceptance.process", return_value=nullcontext(endpoint)), \
                        patch("stock_acceptance.urlopen", return_value=BytesIO(body)):
                    result, metrics = run_trading(options(output), [EVENT], START)
                self.assertEqual(result["status"], "DATA_GAP")
                self.assertEqual(result["counts"]["PASS"], 0)
                first = result["first_difference"]
                self.assertEqual(first["endpoint"], "/api/info")
                self.assertEqual(first["error_type"], error_type)
                self.assertEqual(Path(first["response_file"]).read_bytes(), body)
                self.assertEqual(metrics["sample_count"], 0)

    @unittest.skipUnless(os.getenv("JAVA_TRADING_BOOT_JAR"),
                         "set JAVA_TRADING_BOOT_JAR to run the local HTTP integration")
    def test_synthetic_stock_scenario_runs_http_and_reopens_same_journal(self):
        jar = Path(os.environ["JAVA_TRADING_BOOT_JAR"]).resolve()
        self.assertTrue(jar.is_file(), f"Boot JAR does not exist: {jar}")
        with TemporaryDirectory() as directory:
            output = Path(directory)
            result, metrics = run_trading(options(output, jar), [EVENT], START)
            self.assertEqual(result["status"], "PASS", result["first_difference"])
            self.assertEqual(result["counts"]["PASS"], 1)
            evidence = result["evidence"]
            self.assertTrue(evidence["forced_process_stop"])
            self.assertTrue(evidence["reopened_same_journal"])
            self.assertEqual(evidence["reconciliation_anomalies"], 0)
            self.assertEqual(evidence["scenarios"][0]["source_event"], EVENT)
            self.assertEqual([fill["quantity"] for fill in evidence["scenarios"][0]["fills"]], [3, 1])
            self.assertTrue((output / "engine.log").is_file())
            self.assertEqual(metrics["sample_count"], 1)
            self.assertIsNone(metrics["p99_ns"])
            self.assertGreater(metrics["max_ns"], 0)
