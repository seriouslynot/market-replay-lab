from datetime import date, time
from decimal import Decimal
from http.client import IncompleteRead
from io import BytesIO
import gzip
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from alpaca_iex import boundaries, collect, normalized, read_page, timestamp_ns, utc


class AlpacaIexTest(unittest.TestCase):
    def test_market_time_and_source_precision(self):
        lower, upper = boundaries(date(2026, 12, 8), time(9, 30), time(16))
        self.assertEqual(utc(lower), "2026-12-08T14:30:00.000000000Z")
        self.assertEqual(utc(upper - 1), "2026-12-08T20:59:59.999999999Z")
        row = {"t": "2026-12-08T14:30:00.123456789Z", "p": Decimal("19.0625"),
               "s": 2, "x": "V", "i": 44, "c": []}
        event = normalized("trades", row)
        self.assertEqual(event["time_ns"] - lower, 123456789)
        self.assertEqual(event["price"], "19.0625")
        self.assertEqual(event["venue"], "V")
        self.assertEqual(timestamp_ns("2026-12-08T14:30:00Z"), lower)

    def test_truncated_transport_retries(self):
        class Opener:
            def __init__(self):
                self.calls = 0
            def open(self, *_args, **_kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise IncompleteRead(b"partial")
                return BytesIO(b'{"trades":{}}')
        connection = Opener()
        with patch("alpaca_iex.sleep"):
            self.assertEqual(read_page(object(), connection), b'{"trades":{}}')
        self.assertEqual(connection.calls, 2)

    def test_combines_routes_by_nanosecond_and_stops_on_a_failed_slice(self):
        def fixture(route, symbol, start, stop, headers, target, page_size):
            row = {"t": utc(start + (9 if route == "trades" else 2)), "c": [], "z": "C"}
            if route == "trades":
                row.update(p=Decimal("19.0625"), s=1, x="V", i=9)
            else:
                row.update(bp=Decimal("19.06"), ap=Decimal("19.07"), bs=2, **{"as":3}, bx="V", ax="V")
            return [normalized(route, row)], {"route":route,"pages":1}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("alpaca_iex.download_slice", side_effect=fixture):
                summary = collect("AAPL",date(2026,12,8),time(9,30),time(9,35),
                                  root/"raw",root/"out",("fake-paper","fake-secret"))
            self.assertEqual(summary["status"],"PASS")
            with gzip.open(root/"out/events.jsonl.gz","rt") as replay:
                events = [json.loads(line) for line in replay]
            self.assertEqual([row["event"] for row in events], ["quote","trade"])
            self.assertEqual(events[0]["bid_size_lots"],2)
            with patch("alpaca_iex.download_slice", side_effect=IncompleteRead(b"partial")):
                failed = collect("AAPL",date(2026,12,8),time(9,30),time(9,35),
                                 root/"other-raw",root/"other-out",("fake-paper","fake-secret"))
            self.assertEqual(failed["status"],"INCOMPLETE")
            self.assertFalse((root/"other-out/events.jsonl.gz").exists())

    def test_reports_malformed_trade_and_quote_without_publishing_a_tape(self):
        pages = {"trades": {"AAPL": [{"t": "2026-12-08T14:30:00Z"}]},
                 "quotes": {"AAPL": [{"t": "2026-12-08T14:30:00Z", "bp": 19, "bs": 2,
                                     "bx": "V", "ap": 20, "ax": "V"}]}}
        def response(request, _opener):
            route = "trades" if "/trades?" in request.full_url else "quotes"
            return json.dumps({route: pages[route]}).encode()

        with TemporaryDirectory() as directory, patch("alpaca_iex.read_page", side_effect=response):
            root = Path(directory)
            result = collect("AAPL", date(2026, 12, 8), time(9, 30), time(9, 35),
                             root / "raw", root / "out", ("fake-paper", "fake-secret"))
            self.assertEqual(json.loads((root / "out/report.json").read_text()), result)
            self.assertEqual(result["status"], "INCOMPLETE")
            self.assertFalse((root / "out/events.jsonl.gz").exists())
            for error, field in zip(result["errors"], ("p", "as")):
                self.assertEqual(error["type"], "MarketDataContractError")
                self.assertEqual(error["stage"], "decode_or_validate")
                self.assertIn(f"field '{field}'", error["reason"])
                self.assertTrue(Path(error["raw_file"]).is_file())

    def test_resume_reuses_completed_slice_and_refetches_failed_route(self):
        trade = {"t": "2026-12-08T14:30:00Z", "p": 19, "s": 2, "x": "V", "i": 7}
        quote = {"t": "2026-12-08T14:30:00Z", "bp": 19, "bs": 2, "bx": "V", "ap": 20, "as": 3, "ax": "V"}
        calls = []
        def response(request, _opener):
            route = "trades" if "/trades?" in request.full_url else "quotes"
            calls.append(route)
            if route == "quotes" and calls.count("quotes") == 1:
                raise IncompleteRead(b"partial")
            return json.dumps({route: {"AAPL": [trade if route == "trades" else quote]}}).encode()

        with TemporaryDirectory() as directory, patch("alpaca_iex.read_page", side_effect=response):
            root = Path(directory)
            args = ("AAPL", date(2026, 12, 8), time(9, 30), time(9, 35),
                    root / "raw", root / "out", ("fake-paper", "fake-secret"))
            failed = collect(*args)
            self.assertEqual(failed["status"], "INCOMPLETE")
            self.assertEqual(len(failed["slices"]), 1)
            complete = collect(*args, resume=True)
            self.assertEqual(complete["status"], "PASS")
            self.assertEqual(calls.count("trades"), 1)
            self.assertEqual(calls.count("quotes"), 2)
            self.assertTrue(complete["slices"][0]["reused"])
            self.assertEqual(failed["slices"][0]["sha256"], complete["slices"][0]["sha256"])
            self.assertEqual([complete[route]["rows"] for route in ("trades", "quotes")], [1, 1])


if __name__ == "__main__":
    unittest.main()
