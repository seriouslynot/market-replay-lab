"""Measure a bounded, repeatable synthetic load through the local stock HTTP path."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from math import ceil
from pathlib import Path
import platform
from threading import Event, Thread
import time
from urllib.error import HTTPError, URLError

from stock_acceptance import file_hash, git_version, order_payload, process, write_json


def ns_percentile(values, fraction):
    ordered = sorted(values)
    return ordered[ceil(len(ordered) * fraction) - 1] if ordered else None


def measure(endpoint, rate, seconds):
    # Alternate crossing orders at a fixed price. Every command has a distinct key.
    count = rate * seconds
    samples = []
    stop_sampling = Event()
    start = time.monotonic_ns()

    def queue_samples():
        while not stop_sampling.is_set():
            try:
                depth = endpoint.request("/api/ops/status")["queueDepth"]
                samples.append({"elapsed_ns": time.monotonic_ns() - start, "depth": depth})
            except (OSError, ValueError) as error:
                samples.append({"elapsed_ns": time.monotonic_ns() - start, "error": str(error)})
            stop_sampling.wait(.25)

    def submit(index, due):
        side, client = ("SELL", "A") if index % 2 == 0 else ("BUY", "B")
        command = order_payload(client, side, 100, 1, f"fixed-load-{index}")
        sent = time.monotonic_ns()
        try:
            reply = endpoint.request("/api/orders", "POST", command)
            outcome = reply["outcome"]
        except HTTPError as response:
            with response:
                outcome = json.load(response).get("outcome", f"HTTP_{response.code}")
        except (URLError, TimeoutError) as error:
            outcome = "CLIENT_TIMEOUT" if isinstance(getattr(error, "reason", error), TimeoutError) else "TRANSPORT_ERROR"
        finished = time.monotonic_ns()
        return {"id": index, "outcome": outcome, "dispatch_lag_ns": sent - due,
                "http_round_trip_ns": finished - sent, "scheduled_to_ack_ns": finished - due}

    sampler = Thread(target=queue_samples, daemon=True)
    sampler.start()
    try:
        with ThreadPoolExecutor(max_workers=64) as pool:
            futures = []
            for index in range(count):
                due = start + index * 1_000_000_000 // rate
                remaining = due - time.monotonic_ns()
                if remaining > 0:
                    time.sleep(remaining / 1_000_000_000)
                futures.append(pool.submit(submit, index, due))
            observations = [future.result() for future in futures]
    finally:
        stop_sampling.set()
        sampler.join()
    return observations, samples


def run(args):
    args.output.mkdir(parents=True, exist_ok=False)
    with process(args.java, args.boot_jar, "AAPL", args.output, "app-first") as endpoint:
        initial = endpoint.accounts()
        initial_seq = endpoint.request("/api/book")["journalSeq"]
        protection = endpoint.request("/api/ops/status")["protection"]
        observations, queue = measure(endpoint, args.rate, args.seconds)
        before_restart = endpoint.request("/api/recon/run", "POST")["report"]
        committed = endpoint.accounts()
        final_seq = endpoint.request("/api/book")["journalSeq"]
        drained = endpoint.request("/api/ops/status")["queueDepth"]
    with process(args.java, args.boot_jar, "AAPL", args.output, "app-restarted") as endpoint:
        after_restart = endpoint.request("/api/recon/run", "POST")["report"]
        recovered = endpoint.accounts() == committed and endpoint.request("/api/book")["journalSeq"] == final_seq

    counts = Counter(row["outcome"] for row in observations)
    accepted = [row for row in observations if row["outcome"] == "SUCCESS"]
    deltas = {client: {key: committed[client][key] - initial[client][key] for key in (
        "cashAvailable", "cashFrozen", "positionAvailable", "positionFrozen")}
              for client in ("A", "B")}
    both_sides_filled = counts["SUCCESS"] == len(observations) and len(observations) % 2 == 0
    if both_sides_filled:
        qty = len(observations) // 2
        expected = {client: {"cashAvailable": sign * 100 * qty, "cashFrozen": 0,
                             "positionAvailable": -sign * qty, "positionFrozen": 0}
                    for client, sign in (("A", 1), ("B", -1))}
        balances_match = deltas == expected and final_seq - initial_seq == len(observations)
    else:
        balances_match = None
    depths = [row["depth"] for row in queue if "depth" in row]
    anomalies = {"before": before_restart["anomalies"], "after": after_restart["anomalies"]}
    profile = {"path": "local HTTP -> EngineService -> matching, ledger, GROUP journal -> acknowledgement",
               "workload": "SYNTHETIC_FIXED_ARRIVAL: alternating one-share sell and buy at $1.00",
               "rate_per_second": args.rate, "duration_seconds": args.seconds, "protection": protection,
               "platform": platform.platform(), "boot_jar_sha256": file_hash(args.boot_jar),
               "driver_sha256": file_hash(Path(__file__)),
               "code": {"market-replay-lab": git_version(Path(__file__).resolve().parents[1]),
                        "java-trading-system": git_version(args.engine_repo)},
               "sent": len(observations), "http_responses": len(observations) - counts["TRANSPORT_ERROR"] - counts["CLIENT_TIMEOUT"],
               "succeeded": counts["SUCCESS"], "rejected": sum(counts[key] for key in (
                   "BUSINESS_REJECTED", "QUEUE_FULL", "RATE_LIMITED")), "server_timeouts": counts["TIMEOUT"],
               "client_timeouts": counts["CLIENT_TIMEOUT"], "transport_errors": counts["TRANSPORT_ERROR"],
               "outcomes": dict(counts), "committed_journal_records": final_seq - initial_seq,
               "accepted_p99_http_ns": ns_percentile([r["http_round_trip_ns"] for r in accepted], .99)
               if len(accepted) >= 100 else None,
               "accepted_p99_scheduled_to_ack_ns": ns_percentile([r["scheduled_to_ack_ns"] for r in accepted], .99)
               if len(accepted) >= 100 else None,
               "dispatch_lag_p99_ns": ns_percentile([r["dispatch_lag_ns"] for r in observations], .99),
               "queue_max_sampled_depth": max(depths) if depths else None, "queue_depth_after_drain": drained,
               "queue_samples": queue, "balances_delta": deltas, "all_fills_expected_balances": balances_match,
               "same_state_after_restart": recovered, "reconciliation_anomalies": anomalies}
    profile["status"] = "PASS" if not any(anomalies.values()) and recovered and balances_match and drained == 0 else "REVIEW"
    write_json(args.output / "report.json", profile)
    write_json(args.output / "requests.json", observations)
    print(json.dumps({key: value for key, value in profile.items() if key != "queue_samples"}, indent=2))
    return 0 if profile["status"] == "PASS" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("boot-jar", "engine-repo", "output"):
        parser.add_argument(f"--{name}", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--java", default="java")
    parser.add_argument("--rate", type=int, default=120, help="planned requests per second")
    parser.add_argument("--seconds", type=int, default=10)
    args = parser.parse_args()
    if args.rate <= 0 or args.seconds <= 0 or not 100 <= args.rate * args.seconds <= 5000 or args.rate * args.seconds % 2:
        parser.error("Choose a positive rate and duration that schedule an even count between 100 and 5000")
    raise SystemExit(run(args))
