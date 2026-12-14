"""Read back each funded shard and re-execute a chosen ticker from its durable history."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess


def audit(directory, classpath, symbol, threads, java):
    report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
    if report["status"] != "PASS" or report["full_file_verified"] != 1:
        raise ValueError("Audit requires a complete successful full-file replay")
    batch = report["journal_force_batch_records"]

    def read_worker(index):
        stats = report["workers"][index]["journal"]
        path = directory / f"worker-{index}.journal"
        result = subprocess.run([java, "-Xmx256m", "-cp", classpath, "ItchJournalAudit",
                                 str(path), str(stats["records"]), symbol],
                                stdout=subprocess.PIPE, text=True, check=True)
        name, *fields = result.stdout.strip().split(",")
        records, deposits, trades, symbols, replayed, postings, size = map(int, fields)
        if name != path.name or records != stats["records"] or size != path.stat().st_size:
            raise ValueError(f"Journal size or count differs for {path}")
        if 4 * (deposits + trades) != stats["postings"]:
            raise ValueError(f"Posting count differs for {path}")
        if stats["forces"] != (records + batch - 1) // batch:
            raise ValueError(f"Force count differs for {path}")
        print(f"Verified {name} with {records:,} records", flush=True)
        return dict(records=records, deposits=deposits, trades=trades, symbols=symbols,
                    sample_commands=replayed, sample_postings=postings, bytes=size,
                    forces=stats["forces"], postings=stats["postings"], force_ns=stats["force_ns"])

    with ThreadPoolExecutor(threads) as workers:
        rows = list(workers.map(read_worker, range(report["matching_workers"])))
    totals = {key: sum(row[key] for row in rows) for key in rows[0]}
    if totals["trades"] != report["counts"]["pass"] or totals["symbols"] != report["symbols"]:
        raise ValueError("Trade count or symbol coverage differs from the funded replay")
    if sum(row["sample_commands"] > 0 for row in rows) != 1:
        raise ValueError(f"Expected sample {symbol} in exactly one worker journal")
    return dict(status="PASS", sample_symbol=symbol, totals=totals, workers=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("classpath")
    parser.add_argument("--symbol", default="AAPL")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--java", default="java")
    args = parser.parse_args()
    destination = args.directory / "audit.json"
    try:
        result = audit(args.directory, args.classpath, args.symbol, args.threads, args.java)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        destination.write_text(json.dumps(dict(status="FAIL", reason=str(error))) + "\n", encoding="utf-8")
        raise
    destination.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(result["totals"])
