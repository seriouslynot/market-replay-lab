"""Check the fixed S121025-v50 trials against prior source counts and every output byte."""
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

LAB = Path(__file__).resolve().parents[1]
WINDOWS = {"open": 34200, "middle": 52380, "close": 57300}
POLICIES = ["ORIGINAL", "STATIC", "RESERVE"]


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        while data := stream.read(2 ** 20):
            h.update(data)
    return h.hexdigest()


def source_totals():
    counts = {}
    with (LAB / "results/itch-shadow-day/source-seconds.csv").open() as f:
        for row in csv.DictReader(f):
            parts = [int(x) for x in row["time_et"].split(":")]
            second = sum(a * b for a, b in zip(parts, [3600, 60, 1]))
            require(second not in counts, "Duplicate source second")
            counts[second] = int(row["source_book_updates"])
    return {label: sum(counts[x] for x in range(start, start+600)) for label, start in WINDOWS.items()}


def verify(run, label, policy, expected):
    report = json.loads((run / "report.json").read_text())
    t = report["timed"]
    require(report["status"] == "PASS" and report["window"] == label and report["policy"] == policy, run)
    require(t["book_updates"] == expected and t["compared"] == t["pass"] > 0, run)
    require(not any(t[k] for k in ["data_gap_books", "engine_failure_books", "mismatch", "quarantined_updates"]), run)
    require(report["ending_checked"] + report["ending_excluded"] == 12114, run)
    require(len(report["lane_records"]) == 16, run)
    if policy == "RESERVE":
        require([v["enabled"] for v in report["transfers"]] == ["true", "false"], run)
        require(len(report["workers"]) == 9 and report["workers"][8]["frames"] > 0, run)
    else:
        require(not report["transfers"] and len(report["workers"]) == 8, run)
    return report


def audit_one(task):
    cp, file, count = task
    result = subprocess.run(["java", "-Xmx384m", "-cp", cp, "ItchJournalAudit", str(file), str(count), "IWM"],
                            capture_output=True, text=True)
    require(result.returncode == 0, result.stderr)
    return list(map(int, result.stdout.strip().split(",")[1:]))


def metrics(label, policy, report, baseline):
    j = report["timed_journal"]
    expected = report["timed"]["book_updates"]
    seconds = report["wall_ns"] / 1e9
    waits = [w["wait_ns"] for w in report["workers"]]
    return dict(window=label, policy=policy, updates=expected, compared=report["timed"]["compared"],
                     prep_s=round(report["preparation_ns"]/1e9, 4), elapsed_s=round(seconds, 4),
                     updates_s=round(expected/seconds),
                     change_pct=round((baseline["wall_ns"]/report["wall_ns"]-1)*100, 2),
                     cpu_cores=round(report["cpu_ns"]/report["wall_ns"], 3),
                     gc_s=report["gc_ms"]/1000, wait_s=round(sum(waits)/1e9, 4),
                     worst_wait_worker=waits.index(max(waits)), worst_wait_s=round(max(waits)/1e9, 4),
                     switch_ms=round(sum(x["barrier_ns"] for x in report["transfers"])/1e6, 2),
                     journal_rows=j["records"], postings=j["postings"], forces=j["forces"],
                     force_mean_ms=round(j["force_ns"]/j["forces"]/1e6, 3))


def main(root, cp):
    checks = {}
    rows = []
    expected = source_totals()
    for label in WINDOWS:
        runs = {}
        fingerprints = {}
        for policy in POLICIES:
            run = root / f"{label}-{policy}"
            report = verify(run, label, policy, expected[label])
            runs[policy] = report
            paths = [run / f"lane-{i}.journal" for i in range(16)]
            fingerprints[policy] = [digest(p) for p in paths]
            baseline = runs["ORIGINAL"]
            require(fingerprints[policy] == fingerprints["ORIGINAL"], f"{run}: journal mismatch")
            for field in ("first_timed_ordinal", "warm_updates", "seed_orders", "timed", "ending_checked",
                          "ending_excluded", "lane_records"):
                require(report[field] == baseline[field], f"{run}: {field} differs")
            j = report["timed_journal"]
            require(all(j[k] == baseline["timed_journal"][k] for k in ("records", "postings")), run)
            rows.append(metrics(label, policy, report, baseline))
        print(label, "All three sets of journal hashes agree", flush=True)
        tasks = [(cp, root / f"{label}-ORIGINAL/lane-{i}.journal", count)
                 for i, count in enumerate(runs["ORIGINAL"]["lane_records"])]
        with ThreadPoolExecutor(max_workers=4) as pool:
            audit = dict(zip(["records", "deposits", "fills", "symbols", "iwm_replayed", "iwm_postings", "bytes"],
                             map(sum, zip(*pool.map(audit_one, tasks)))))
        require(audit["iwm_replayed"] > 0 and audit["records"] == sum(runs["ORIGINAL"]["lane_records"]), audit)
        checks[label] = dict(source_updates=expected[label], sha256=fingerprints, audit_including_seed_and_tail=audit)
        print(label, audit, flush=True)
    with (root / "metrics.csv").open("w", newline="") as f:
        output = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        output.writeheader()
        output.writerows(rows)
    (root / "checks.json").write_text(json.dumps(checks, indent=2) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
