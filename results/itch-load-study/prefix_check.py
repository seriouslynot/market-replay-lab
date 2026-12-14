"""Compare the same source prefix across the four- and eight-worker runs."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys


def collect(directory, last_frame):
    histories = defaultdict(sha256)
    deposits = defaultdict(list)
    rows = 0
    for shard in sorted(directory.glob("worker-*.journal")):
        shard_deposits = defaultdict(list)
        previous = 0
        last_in_file = 0
        extra = False
        with shard.open("rb") as stream:
            for line in stream:
                symbol, epoch, ordinal, body = line.split(b"\t", 3)
                frame = int(ordinal)
                if frame < previous:
                    raise ValueError("Source ordinals decreased")
                if frame > last_frame:
                    extra = True
                    break
                last_in_file = frame
                previous = frame
                histories[symbol].update(line)
                if body.split(b"|", 2)[1] == b"D":
                    shard_deposits[symbol].append((epoch, frame, body))
                rows += 1
            for key, entries in shard_deposits.items():
                for epoch, frame, body in entries:
                    marker = "end" if not extra and frame == last_in_file else frame
                    deposits[key].append((epoch, marker, body))
    return rows, {key: value.digest() for key, value in histories.items()}, deposits


if __name__ == "__main__":
    short, full = map(Path, sys.argv[1:])
    reference = json.loads((short / "report.json").read_text())
    session = json.loads((full / "report.json").read_text())
    if reference["status"] != "PASS" or session["status"] != "PASS" or not session["full_file_verified"]:
        raise ValueError("Both inputs must be verified runs")
    for key in ("archive", "archive_bytes", "engine_revision", "symbols"):
        if reference[key] != session[key]:
            raise ValueError(f"Inputs differ on {key}")
    cutoff = reference["frames_scanned"]
    n, left, deposits = collect(short, cutoff)
    m, right, _ = collect(full, cutoff)
    if len(left) != reference["symbols"] or n != sum(w["journal"]["records"] for w in reference["workers"]):
        raise ValueError("Missing prefix records")
    shared = left.keys() & right.keys()
    differences = sum(left[key] != right[key] for key in shared)
    short_only = left.keys() - right.keys()
    for key in short_only:
        pair = deposits[key]
        if len(pair) != 2 or any(epoch != b"1" or marker != "end" for epoch, marker, _ in pair):
            raise ValueError(f"Unexpected short-only history for {key}")
        for seq, account in enumerate(["itch-maker", "shadow-taker"], 1):
            expected = f"{seq}|D|{account}|100000000000000000|1000000000000|".encode()
            if not pair[seq - 1][2].startswith(expected):
                raise ValueError(f"Unexpected funding for {key}")
    result = dict(last_frame=cutoff, end_et_exclusive=reference["until_et_exclusive"],
                  workers=[reference["matching_workers"], session["matching_workers"]],
                  symbols=len(left), records=[n, m], shared_symbols=len(shared), shared_hash_mismatches=differences,
                  short_only_funding_pairs=len(short_only), full_only_symbols=len(right.keys() - left.keys()))
    print(result)
    if n - m != 2 * len(short_only) or differences or right.keys() - left.keys():
        raise ValueError("Prefix differs across runs")
    Path("prefix.json").write_text(json.dumps(result, indent=2) + "\n")
