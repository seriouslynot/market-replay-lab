"""Combine clean full-speed measurements and preserve evidence of interrupted runs."""
import csv
import json
from pathlib import Path
import sys

from check_worker_trials import metrics, verify, require, source_totals, WINDOWS, POLICIES, digest


def process_stats(path):
    lines = path.read_text().splitlines()
    wall = float(lines[0].split()[0])
    footprint = int(next(line for line in lines if "peak memory footprint" in line).split()[0])
    return wall, footprint


def main(root, out):
    checks = json.loads((root / "checks.json").read_text())
    observed = source_totals()
    rows, evidence = [], {}
    for label in WINDOWS:
        for policy in POLICIES:
            name = label + "-" + policy
            original = verify(root / name, label, policy, observed[label])
            process_wall, rss = process_stats(root / (name + ".time"))
            record = dict(first=original, first_process_s=process_wall)
            result = original
            selection = "first"
            if label != "open":
                rerun = root / "retry" / name
                result = verify(rerun, label, policy, observed[label])
                v = json.loads((rerun / "verification.json").read_text())
                require(v["matched_reference"] and v["sha256"] == checks[label]["sha256"][policy], name)
                require(result["timed"] == original["timed"], name)
                require(abs(v["monotonic_s"] - v["process_s"]) < 2, f"{name}: clock interruption")
                process_wall, rss = process_stats(rerun / "process.time")
                require(abs(process_wall - v["monotonic_s"]) < 2, f"{name}: inconsistent external time")
                record.update(retry=result, retry_process_s=process_wall, retry_verification=v)
                selection = "retry"
            if policy == "ORIGINAL":
                baseline = result
            r = metrics(label, policy, result, baseline)
            r.update(selection=selection, process_s=process_wall, peak_gib=round(rss/2**30,3),
                     checked=result["ending_checked"], excluded=result["ending_excluded"])
            rows.append(r)
            evidence[name] = record
    meta = dict(source_sha256=(root / "source.sha256").read_text().split()[0],
                routes_sha256=digest(root / "routes.csv"), results=evidence, checks=checks)
    with (out / "metrics.csv").open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    (out / "evidence.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
