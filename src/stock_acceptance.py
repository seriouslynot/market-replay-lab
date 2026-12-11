"""Bounded one-stock Nasdaq ITCH acceptance against a fresh java-trading-system process."""
import argparse
from collections import Counter
from contextlib import contextmanager
import csv
from datetime import date, datetime, time as daytime
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

NS = 1_000_000_000
EXEC_TYPES = "ECPQ"
SOURCE = "https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/"
SPEC = "https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification_5.0.pdf"
COUNTS = ("PASS", "MISMATCH", "DATA_GAP", "UNSUPPORTED", "INSUFFICIENT_OBSERVABILITY")


class Difference(Exception):
    def __init__(self, step, expected, actual, context):
        super().__init__(step)
        self.details = dict(step=step, expected=expected, actual=actual, **context)


class EndpointResponseError(ValueError):
    def __init__(self, path, reason, response_file, error_type):
        super().__init__(reason)
        self.details = {"step": "decode or validate Java response", "endpoint": path,
                        "reason": reason, "response_file": str(response_file), "error_type": error_type}


def expect(step, expected, actual, context):
    if actual != expected:
        raise Difference(step, expected, actual, context)


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def metadata_for_raw(args):
    # The session date comes from Nasdaq's named artifact, never from the current clock.
    basename = urlsplit(args.source_url).path.rsplit("/", 1)[-1]
    match = re.fullmatch(r"(\d{8})\.NASDAQ_ITCH50\.gz", basename)
    alternate = re.fullmatch(r"S(\d{6})-v50\.txt\.gz", basename)
    if not args.source_url.startswith(SOURCE) or not (match or alternate):
        raise ValueError("Expected an official Nasdaq ITCH 5.0 sample URL with a dated artifact name")
    actual = datetime.strptime(match[1], "%m%d%Y").date() if match else datetime.strptime(alternate[1], "%m%d%y").date()
    if args.requested_date != actual:
        raise ValueError(f"Requested {args.requested_date} but the selected Nasdaq artifact is {actual}")
    return actual


def time_ns(text):
    t = daytime.fromisoformat(text)
    if t.tzinfo is not None:
        raise ValueError("Use an unzoned exchange wall time in America/New_York")
    return (t.hour * 3600 + t.minute * 60 + t.second) * NS + t.microsecond * 1000


def load_opening(path):
    with path.open(newline="") as source:
        result = {}
        for row in csv.DictReader(source, delimiter="\t"):
            ref = row["order_ref"]
            expect("unique starting order reference", False, ref in result, {"order_ref": ref})
            result[ref] = {
                "side": row["side"], "price_x10000": int(row["price_x10000"]),
                "remaining_shares": int(row["remaining_shares"]), "priority": int(row["file_ordinal"]),
            }
        return result


def report(counts, first=None, exclusions=None):
    totals = {status: counts[status] for status in COUNTS}
    comparable = totals["PASS"] + totals["MISMATCH"]
    count = sum(totals.values())
    result = next((status for status in ("DATA_GAP", "MISMATCH", "PASS", "UNSUPPORTED")
                   if totals[status]), "INSUFFICIENT_OBSERVABILITY")
    return {"status": result, "counts": totals, "total": count, "comparable": comparable,
            "coverage": {"comparable": comparable, "eligible_input": count},
            "first_difference": first, "exclusions": dict(exclusions or {})}


def depth_snapshot(orders):
    grouped = {"B": Counter(), "S": Counter()}
    for order in orders.values():
        grouped[order["side"]][order["price_x10000"]] += order["remaining_shares"]
    result = {}
    for side, name in (("B", "bids"), ("S", "asks")):
        group = grouped[side]
        prices = sorted(group, reverse=side == "B")[:5]
        result[name] = [{"price_x10000": price, "shares": group[price]} for price in prices]
    return result


def verify_book(opening, events, start, end, trades_path):
    """Independently apply wire fields to order state and compare the exporter snapshots."""
    counts = Counter()
    exclusions = Counter()
    last_ordinal, last_time = 0, start
    opening = dict(opening)
    starting_depth = depth_snapshot(opening)
    matches = set()
    with trades_path.open("w", newline="", encoding="utf-8") as tape:
        writer = csv.writer(tape, lineterminator="\n")
        writer.writerow(["file_ordinal", "event_ns_et", "message", "order_ref", "match_ref", "maker_side",
                         "price_x10000", "shares", "notional_x10000", "price_basis", "printable", "cross_type"])
        for event in events:
            ref, kind = event["order_ref"], event["message"]
            before = opening.get(ref)
            context = {"source_event": event, "input_state": before}
            try:
                stamp, ordinal = event["event_ns_et"], event["file_ordinal"]
                if not start <= stamp < end or stamp < last_time or ordinal <= last_ordinal:
                    counts["DATA_GAP"] += 1
                    return report(counts, dict(step="event order", **context), exclusions)
                last_time, last_ordinal = stamp, ordinal
                expect("before order", before, event["before"], context)
                raw_price, qty = event["source_price_x10000"], event["source_shares"]
                after = None
                if kind in {"A", "F", "U"}:
                    new_ref = event["replacement_ref"] if kind == "U" else ref
                    side = before["side"] if kind == "U" else event["wire_side"]
                    expect("valid resting order", True, side in {"S", "B"} and raw_price > 0 and qty > 0, context)
                    expect("new order reference absent", False, new_ref in opening, context)
                    if kind == "U":
                        del opening[ref]
                    after = dict(side=side, price_x10000=raw_price, remaining_shares=qty, priority=ordinal)
                    opening[new_ref] = after
                elif kind in {"E", "C", "X", "D"}:
                    expect("resting order present", True, before is not None, context)
                    remaining = before["remaining_shares"] - qty if kind != "D" else 0
                    expect("nonnegative remaining shares", True, remaining >= 0, context)
                    if remaining:
                        after = dict(before, remaining_shares=remaining)
                        opening[ref] = after
                    else:
                        del opening[ref]
                expect("remaining order", after, event["after"], context)
                if kind == "B":
                    # A broken trade identifies a prior print. It does not resurrect a resting order.
                    exclusions["broken_trade_no_book_mutation"] += 1
                    counts["UNSUPPORTED"] += 1
                    continue
                if kind in EXEC_TYPES:
                    match = event["match_ref"]
                    if match in matches:
                        counts["DATA_GAP"] += 1
                        return report(counts, dict(step="duplicate match number", **context), exclusions)
                    matches.add(match)
                    derived = before["price_x10000"] if kind == "E" else raw_price
                    expect("execution price", derived, event["trade_price_x10000"], context)
                    expect("price basis", "resting_order" if kind == "E" else "wire", event["price_basis"], context)
                    writer.writerow([ordinal, stamp, kind, ref, match, before["side"] if before else None,
                                     derived, qty, derived * qty, event["price_basis"], event["printable"],
                                     event.get("cross_type")])
                counts["PASS"] += 1
            except (Difference, TypeError) as problem:
                counts["MISMATCH"] += 1
                details = problem.details if isinstance(problem, Difference) else dict(step=str(problem), **context)
                return report(counts, details, exclusions)
    result = report(counts, exclusions=exclusions)
    result["depth_checkpoints"] = {"opening": starting_depth, "closing": depth_snapshot(opening)}
    return result


def shadow(events):
    exclusions = Counter()
    for event in events:
        kind = event["message"]
        if kind in {"E", "C"}:
            exclusions["visible_maker_original_taker_unknown"] += 1
        elif kind == "P":
            exclusions["non_displayed_order_inputs_unknown"] += 1
        elif kind == "Q":
            exclusions["auction_inputs_and_rules_unavailable"] += 1
        elif kind == "B":
            exclusions["broken_trade_reversal_outside_target"] += 1
    return report(Counter(INSUFFICIENT_OBSERVABILITY=sum(exclusions.values())), exclusions=exclusions)


class TradingEndpoint:
    def __init__(self, port, directory, label):
        self.base = f"http://127.0.0.1:{port}"
        self.response_file = directory / f"{label}-invalid-response.json"

    def request(self, path, method="GET", data=None):
        headers = {"Content-Type": "application/json", "X-Admin-Token": "local-stock-acceptance"}
        body = None if data is None else json.dumps(data).encode("utf-8")
        with urlopen(Request(self.base + path, body, method=method, headers=headers), timeout=10) as response:
            raw = response.read()
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as problem:
            self.response_file.write_bytes(raw)
            raise EndpointResponseError(path, str(problem), self.response_file, type(problem).__name__) from problem
        if path == "/api/info" and (
            not isinstance(payload, dict) or not isinstance(payload.get("symbol"), str)
            or any(type(payload.get(key)) is not int for key in ("priceScale", "cashScale"))
        ):
            self.response_file.write_bytes(raw)
            raise EndpointResponseError(path, "Expected symbol (string), priceScale and cashScale (integers)",
                                        self.response_file, "UnexpectedShape")
        return payload

    def accounts(self):
        return {row["accountId"]: row for row in self.request("/api/accounts")}


@contextmanager
def process(java, jar, symbol, directory, label):
    with socket.socket() as local:
        local.bind(("127.0.0.1", 0))
        port = local.getsockname()[1]
    endpoint = TradingEndpoint(port, directory, label)
    command = [java, "-jar", str(jar), "--server.address=127.0.0.1", f"--server.port={port}",
               f"--trading.symbol={symbol}", f"--trading.journal-path={directory / 'engine.log'}",
               "--trading.journal-fsync=GROUP", "--trading.admin-token=local-stock-acceptance",
               "--trading.seed-demo-accounts=true"]
    log = directory / f"{label}.log"
    with log.open("wb") as output:
        worker = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT)
        try:
            for _ in range(120):
                if worker.poll() is not None:
                    break
                try:
                    if endpoint.request("/actuator/health")["status"] == "UP":
                        break
                except (URLError, TimeoutError):
                    pass
                time.sleep(.15)
            else:
                raise RuntimeError(f"java-trading-system health check timed out; see {log}")
            if worker.poll() is not None:
                raise RuntimeError(f"java-trading-system exited; see {log}")
            yield endpoint
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.wait(timeout=15)


def order_payload(client, direction, price, qty, key):
    return dict(clientId=client, side=direction, price=price, quantity=qty, clientOrderId=key)


def order_summary(view):
    return [view[k] for k in ("status", "filledQuantity", "remainingQuantity", "cancelledQuantity")]


def trading_scenario(endpoint, event, index, completed, timing):
    price = event["source_price_x10000"] // 100
    quantity = max(2, min(event["source_shares"], 5))
    context = {"source_event": event, "scenario": index, "mode": "MARKET_DERIVED_SYNTHETIC"}
    def check(step, expected, actual):
        expect(step, expected, actual, context)

    accounts_start = endpoint.accounts()
    context["input_state"] = {key: accounts_start[key] for key in ("A", "B", "C", "D")}
    def place(client, side, price_cents, shares, suffix):
        cmd = order_payload(client, side, price_cents, shares, f"stock-{index}-{suffix}")
        reply = endpoint.request("/api/orders", "POST", cmd)
        check("place outcome", "SUCCESS", reply["outcome"])
        check("new command acknowledgement", False, reply["duplicate"])
        return cmd, reply

    reserve_price = price - 1
    _, resting_bid = place("B", "BUY", reserve_price, quantity, "cash-reserve")
    reserved_bid_id = resting_bid["order"]["orderId"]
    initial_buyer = accounts_start["B"]
    frozen_cash = reserve_price * quantity
    check("buyer cash reserve",
          dict(initial_buyer, cashAvailable=initial_buyer["cashAvailable"] - frozen_cash,
               cashFrozen=initial_buyer["cashFrozen"] + frozen_cash), endpoint.accounts()["B"])
    cash_cancel = endpoint.request(f"/api/orders/{reserved_bid_id}?clientId=B", "DELETE")
    check("resting bid cancellation", ["CANCELLED", 0, 0, quantity], order_summary(cash_cancel["order"]))
    check("buyer cash release", initial_buyer, endpoint.accounts()["B"])

    _, worse = place("D", "SELL", price + 1, quantity, "worse")
    _, first = place("A", "SELL", price, quantity, "first")
    _, second = place("C", "SELL", price, quantity, "second")
    initial_orders = [worse["order"], first["order"], second["order"]]
    reserved = endpoint.accounts()
    for client in ("D", "A", "C"):
        check("maker inventory reserve", accounts_start[client]["positionFrozen"] + quantity,
              reserved[client]["positionFrozen"])
        check("maker available inventory reserve", accounts_start[client]["positionAvailable"] - quantity,
              reserved[client]["positionAvailable"])

    buy_cmd, buy = place("B", "BUY", price + 1, quantity + 1, "buy")
    context["synthetic_taker"] = buy_cmd
    output = [[trade[k] for k in ("sellOrderId", "price", "quantity", "takerSide")] for trade in buy["trades"]]
    check("price-time and fills", [[first["order"]["orderId"], price, quantity, "BUY"],
          [second["order"]["orderId"], price, 1, "BUY"]], output)
    check("taker fill", ["FILLED", quantity + 1, 0, 0], order_summary(buy["order"]))
    maker_id = second["order"]["orderId"]
    view = endpoint.request(f"/api/orders/{maker_id}")
    check("remaining partial fill", ["PARTIALLY_FILLED", 1, quantity - 1, 0], order_summary(view))
    for maker in (second["order"], worse["order"]):
        reply = endpoint.request(f"/api/orders/{maker['orderId']}?clientId={maker['clientId']}", "DELETE")
        check("cancelled remainder", "CANCELLED", reply["status"])
    timing.append(time.monotonic_ns())
    account_after = endpoint.accounts()
    for client, cash_delta, position_delta in (("A", price * quantity, -quantity), ("C", price, -1),
                                                ("B", -price * (quantity + 1), quantity + 1), ("D", 0, 0)):
        initial = accounts_start[client]
        expected = dict(initial, cashAvailable=initial["cashAvailable"] + cash_delta,
                        positionAvailable=initial["positionAvailable"] + position_delta)
        check("settlement, release and no outstanding reserve", expected, account_after[client])

    postings = endpoint.request("/api/postings?limit=30")
    for trade in buy["trades"]:
        volume, seller = trade["quantity"], trade["sellClientId"]
        reference = f"T{trade['tradeId']}"
        actual = sorted((p["accountId"], p["asset"], p["amount"]) for p in postings if p["reference"] == reference)
        expected = sorted([("B", "CASH", -price * volume), (seller, "CASH", price * volume),
                           ("B", "POSITION", volume), (seller, "POSITION", -volume)])
        check("double-entry trade posting", expected, actual)

    retry = endpoint.request("/api/orders", "POST", buy_cmd)
    check("idempotent retry", [True, buy["order"], buy["trades"]],
          [retry["duplicate"], retry["order"], retry["trades"]])
    final_orders = {str(order["orderId"]): endpoint.request(f"/api/orders/{order['orderId']}")
                    for order in [*initial_orders, buy["order"], resting_bid["order"]]}
    check("terminal maker states", [["CANCELLED", 0, 0, quantity], ["FILLED", quantity, 0, 0],
          ["CANCELLED", 1, 0, quantity - 1]], [order_summary(view) for view in list(final_orders.values())[:3]])
    completed.append(dict(source_event=event, synthetic_taker=buy_cmd, fills=buy["trades"],
                          orders=final_orders, retry=retry, accounts=account_after))


def run_trading(args, events, start):
    counts = Counter()
    first = None
    finished = []
    timing = []
    schedule = []
    eligible = []
    excluded = Counter()
    for event in events:
        if event["message"] not in {"A", "F"}:
            excluded["not_a_displayed_add"] += 1
            continue
        price, subcent = divmod(event["source_price_x10000"], 100)
        if subcent:
            excluded["not_exact_in_java_cents"] += 1
            continue
        if price <= 1:
            excluded["not_enough_price_room_for_scenario"] += 1
            continue
        eligible.append(event)
    slots = min(len(eligible), args.scenarios)
    if slots == 0:
        return report(counts, exclusions=excluded), {}
    # Sample evenly across the eligible tape in source ordinal order.
    choose = [eligible[i * len(eligible) // slots] for i in range(slots)]
    excluded["eligible_add_outside_sample"] = len(eligible) - slots
    try:
        with process(args.java, args.boot_jar, args.symbol, args.output, "app-first") as endpoint:
            info = endpoint.request("/api/info")
            expect("java-trading-system symbol and units", [args.symbol, 2, 2],
                   [info[key] for key in ("symbol", "priceScale", "cashScale")], {})
            epoch = time.monotonic_ns()
            for index, event in enumerate(choose):
                due = epoch + int(Decimal(event["event_ns_et"] - start) / args.speed)
                delay = due - time.monotonic_ns()
                if delay > 0:
                    time.sleep(delay / NS)
                sent = time.monotonic_ns()
                trading_scenario(endpoint, event, index, finished, timing)
                schedule.append({"file_ordinal": event["file_ordinal"], "dispatch_lag_ns": sent - due,
                                 "scheduled_to_final_cancel_ack_ns": timing[-1] - due})
                counts["PASS"] += 1
            before = endpoint.accounts()
            balance = endpoint.request("/api/recon/run", "POST")["report"]
            final_seq = endpoint.request("/api/book")["journalSeq"]
            expect("reconciliation before termination", [], balance["anomalies"], {})
        with process(args.java, args.boot_jar, args.symbol, args.output, "app-restarted") as endpoint:
            expect("recovered accounts", before, endpoint.accounts(), {})
            expect("recovered journal sequence", final_seq, endpoint.request("/api/book")["journalSeq"], {})
            for case in finished:
                context = {"source_event": case["source_event"], "input_state": case["synthetic_taker"]}
                for order_id, expected in case["orders"].items():
                    expect("recovered order", expected, endpoint.request(f"/api/orders/{order_id}"), context)
                actual = endpoint.request("/api/orders", "POST", case["synthetic_taker"])
                expect("recovered idempotent acknowledgement", case["retry"], actual, context)
            expect("retry did not append records", final_seq, endpoint.request("/api/book")["journalSeq"], {})
            expect("reconciliation after recovery", [],
                   endpoint.request("/api/recon/run", "POST")["report"]["anomalies"], {})
    except Difference as problem:
        counts["MISMATCH"] += 1
        first = problem.details
    except EndpointResponseError as problem:
        counts["DATA_GAP"] += 1
        first = problem.details
    except (URLError, OSError, RuntimeError) as problem:
        counts["DATA_GAP"] += 1
        first = {"step": "test process or HTTP", "reason": str(problem), "completed": len(finished)}
    result = report(counts, first, excluded)
    result["evidence"] = {"scenarios": finished, "forced_process_stop": first is None,
                          "reopened_same_journal": first is None, "reconciliation_anomalies": 0 if first is None else None}
    observed = [row["scheduled_to_final_cancel_ack_ns"] for row in schedule]
    performance = {"path": "scheduled synthetic scenario to final cancel acknowledgement; serial local HTTP, "
                   "EngineService queue, matching, ledger, append and GROUP force, including scenario setup and checks",
                   "sample_count": len(observed), "max_ns": max(observed, default=None), "p99_ns": None,
                   "scenarios": schedule}
    return result, performance


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def git_version(directory):
    git = lambda *parts: subprocess.check_output(["git", *parts], cwd=directory, text=True).strip()
    return {"revision": git("rev-parse", "HEAD"), "tracked_changes": bool(git("status", "--porcelain", "--untracked-files=no"))}


def run(args):
    actual = metadata_for_raw(args)
    start, end = time_ns(args.start), time_ns(args.end)
    if not 0 < end - start <= 60 * NS or not args.speed.is_finite() or not Decimal(".1") <= args.speed <= 20:
        raise ValueError("Choose a window of up to 60 seconds and a speed in [0.1, 20]")
    if not 1 <= args.scenarios <= 12:
        raise ValueError("Choose between 1 and 12 synthetic scenarios")
    retrieved = datetime.fromisoformat(args.fetched_at.replace("Z", "+00:00"))
    if retrieved.tzinfo is None:
        raise ValueError("--fetched-at must include the time zone")
    if not 0 < args.raw.stat().st_size <= args.archive_bytes:
        raise ValueError("The raw file length must be positive and no larger than the source archive")
    args.output.mkdir(parents=True, exist_ok=False)
    root = Path(__file__).resolve().parents[1]
    manifest = {
        "venue": "Nasdaq Stock Market", "data_mode": "HISTORICAL_FIXED_SAMPLE", "protocol": "TotalView-ITCH 5.0",
        "protocol_spec": SPEC, "time_zone": "America/New_York", "requested_date": str(args.requested_date),
        "actual_date": str(actual), "symbol": args.symbol, "window_et": [args.start, args.end],
        "source_url": args.source_url, "raw_local_path": str(args.raw), "fetched_at": retrieved.isoformat(),
        "observed_gzip_bytes": args.raw.stat().st_size, "archive_content_length": args.archive_bytes,
        "archive_length_matches": args.raw.stat().st_size == args.archive_bytes,
        "raw_sha256": file_hash(args.raw), "speed": str(args.speed), "scenarios_requested": args.scenarios,
        "units": {"price_x10000": "USD x 10000", "shares": "whole equity shares",
                  "notional_x10000": "USD x 10000", "java_trading_system_price": "USD cents, exact conversion only"},
        "identity": "file_ordinal is the physical ITCH frame number; tracking number is not a sequence",
        "unknown": "archive does not provide receive time or transport sequence; stored as JSON null",
        "filter": "one stock locate, warm up visible book from file start, emit [start, end), A/F/X/D/U/E/C/P/Q/B",
        "code": {"market-replay-lab": git_version(root), "java-trading-system": git_version(args.engine_repo),
                 "boot_jar_sha256": file_hash(args.boot_jar)},
    }
    write_json(args.output / "manifest.json", manifest)
    parsed = subprocess.run([args.java, "-cp", str(args.classes), "ItchWindow", str(args.raw), str(args.output),
                             args.symbol, args.start, args.end], capture_output=True, text=True)
    if parsed.returncode:
        failure = report(Counter(DATA_GAP=1), {"step": "raw ITCH continuity", "reason": parsed.stderr.strip()})
        manifest["continuity"] = "DATA_GAP"
        write_json(args.output / "manifest.json", manifest)
        write_json(args.output / "report.json", {"A": failure,
                   "B": report(Counter(DATA_GAP=1)), "C": report(Counter(DATA_GAP=1))})
        return 1
    manifest["continuity"] = "BOUNDED_FILE_PREFIX_REACHED_EXCLUSIVE_END"
    manifest["normalized_sha256"] = {name: file_hash(args.output / name) for name in ("opening.tsv", "events.jsonl")}
    events = [json.loads(line) for line in (args.output / "events.jsonl").read_text().splitlines()]
    summary = json.loads((args.output / "export.json").read_text())
    result_a = verify_book(load_opening(args.output / "opening.tsv"), events, start, end, args.output / "trades.csv")
    if result_a["status"] == "PASS":
        write_json(args.output / "depth.json", result_a["depth_checkpoints"])
        manifest["normalized_sha256"]["depth.json"] = file_hash(args.output / "depth.json")
        result_b, performance = run_trading(args, events, start)
        result_c = shadow(events)
    else:
        result_b, performance = report(Counter(DATA_GAP=1)), {}
        result_c = report(Counter(DATA_GAP=1))
    manifest["normalized_sha256"]["trades.csv"] = file_hash(args.output / "trades.csv")
    write_json(args.output / "manifest.json", manifest)
    write_json(args.output / "report.json", {"data": {key: manifest[key] for key in (
        "requested_date", "actual_date", "venue", "window_et", "symbol", "data_mode", "speed")},
        "input": summary, "message_types": dict(Counter(event["message"] for event in events)),
        "A": result_a, "B": result_b, "C": result_c, "performance": performance})
    for label, result in (("A", result_a), ("B", result_b), ("C", result_c)):
        print(label, result["status"], result["counts"])
    return 0 if result_a["status"] == result_b["status"] == "PASS" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("raw", "output", "classes", "boot-jar", "engine-repo"):
        parser.add_argument(f"--{name}", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--fetched-at", required=True)
    parser.add_argument("--archive-bytes", type=int, required=True)
    parser.add_argument("--requested-date", type=date.fromisoformat, required=True)
    parser.add_argument("--symbol", default="AAPL")
    parser.add_argument("--start", default="09:31:00")
    parser.add_argument("--end", default="09:31:05")
    parser.add_argument("--java", default="java")
    parser.add_argument("--speed", type=Decimal, default=Decimal(1))
    parser.add_argument("--scenarios", type=int, default=8)
    try:
        raise SystemExit(run(parser.parse_args()))
    except (ValueError, InvalidOperation) as error:
        parser.error(str(error))
