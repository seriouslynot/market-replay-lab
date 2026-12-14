"""Aggregate local source and journal joins for the December 10, 2025 case study."""
import csv
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np

BASELINE = Path(__file__).resolve().parent.parent / "itch-funded-day"
OPEN, NOON, CLOSE = 34200, 43200, 57600
WORKERS = 8


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(name):
    with Path(name).open() as stream:
        return list(csv.DictReader(stream))


def write(name, rows):
    with Path(name).open("w", newline="") as stream:
        output = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        output.writeheader()
        output.writerows(rows)


def clock(second):
    return f"{second // 3600:02}:{second // 60 % 60:02}:{second % 60:02}"


def verify_example():
    events = read("example.csv")
    by_frame = {row["frame"]: [] for row in events}
    for file in Path().glob("cfa-*.tsv"):
        with file.open() as source:
            for line in source:
                symbol, epoch, frame, body = line.rstrip().split("\t")
                if frame in by_frame:
                    by_frame[frame].append((epoch, body.split("|"), len(line)))
    size = changes = 0
    order_id = epoch_id = price = None
    minutes = {}
    for row in events:
        group = by_frame[row["frame"]]
        size += sum(entry[2] for entry in group)
        actions = [fields[1] for _, fields, _ in group]
        require(actions == {"A": ["P"], "U": ["C", "P"], "D": ["C"]}[row["type"]], row)
        if "C" in actions:
            require(group[0][0] == epoch_id and group[0][1][2] == order_id, row)
        if "P" in actions:
            epoch_id, fields, _ = group[-1]
            require(fields[3:8] == [row["ref"], "CFA", "SELL", row["price"], "100"], row)
            order_id = fields[8]
            if price is not None and price != int(row["price"]):
                changes += 1
            price = int(row["price"])
        minute = int(row["time_ns"]) // 60_000_000_000
        sample = minutes.setdefault(minute, dict(minute_et=clock(minute * 60), replacements=0,
                                                  min_price=price, max_price=price))
        sample["min_price"] = min(price, sample["min_price"])
        sample["max_price"] = max(price, sample["max_price"])
        sample["replacements"] += int(row["type"] == "U")
    require(len(events) == changes + 2 == 23985, "CFA chain length")
    write("cfa-minutes.csv", list(minutes.values()))
    return dict(start_ns=int(events[0]["time_ns"]), end_ns=int(events[-1]["time_ns"]),
                price_changes=changes, local_cancels=changes + 1, journal_bytes=size)


def origins(report, audit):
    counts = defaultdict(Counter)
    for row in read("cancel-origins.csv"):
        counts[row["source"]].update({k: int(v) for k, v in row.items() if k not in ("worker", "source")})
    total = sum(counts.values(), Counter())
    run = report["counts"]
    suspensions = counts["A"] + counts["F"]
    require(suspensions["distinctFrames"] == run["rebuilds"], "Suspended book count")
    require(total["cancels"] == run["cancel_commands"] + suspensions["cancels"], "Cancel count")
    require(total["cancels"] + run["place_commands"] + run["ioc_commands"]
            + run["modify_commands"] + audit["totals"]["deposits"] == audit["totals"]["records"], "Total rows")
    write("origin-totals.csv", [dict(source=k, **v) for k, v in sorted(counts.items())] + [dict(source="total", **total)])


def batches(worker):
    rows = np.memmap(f"load-{worker}.bin", dtype=">i4", mode="r").reshape(-1, 4)
    for start in range(0, len(rows), 500000):
        yield rows[start:start + 500000].astype(np.int64).T


def assign(weights, original=None, failed=None):
    """Keep surviving owners fixed during failover. Break ties by symbol index and worker ID."""
    if original is None:
        owners = np.full(len(weights), -1)
    else:
        owners = original.copy()
        owners[owners == failed] = -1
    fixed = owners >= 0
    loads = np.bincount(owners[fixed], weights[fixed], minlength=WORKERS)
    if failed is not None:
        loads[failed] = np.inf
    for i in np.argsort(-weights, kind="stable"):
        if owners[i] < 0:
            owners[i] = np.argmin(loads)
            loads[owners[i]] += weights[i]
    return owners


def simulate(symbols, audit, report):
    n = len(symbols)
    observed = np.full(n, -1)
    morning = np.zeros(n, dtype=np.int64)
    work = np.zeros((2, n), dtype=np.int64)
    actual = np.zeros((2, 86400, WORKERS), dtype=np.int64)
    for worker in range(WORKERS):
        for second, index, rows, size in batches(worker):
            require(np.all((observed[index] == -1) | (observed[index] == worker)), "Symbol has two owners")
            observed[index] = worker
            train = (second >= OPEN) & (second < NOON)
            np.add.at(morning, index[train], rows[train])
            for metric, values in enumerate((rows, size)):
                np.add.at(work[metric], index, values)
                np.add.at(actual[metric, :, worker], second, values)
        stats = audit["workers"][worker]
        require(actual[:, :, worker].sum(axis=1).tolist() == [stats["records"], stats["bytes"]], "Shard totals")
    require(np.all(observed >= 0), "Missing symbol")
    by_morning = assign(morning)
    failed = int(np.argmax(actual[0].sum(axis=0)))
    redirected = observed.copy()
    redirected[redirected == failed] = (failed + 1) % WORKERS
    models = {"morning": by_morning, "one_neighbor": redirected, "spread_failed": assign(morning, observed, failed)}
    views = {"recorded": actual, **{name: np.zeros_like(actual) for name in models}}
    for worker in range(WORKERS):
        for second, index, rows, size in batches(worker):
            test = (second >= NOON) & (second < CLOSE + 5)
            for name, owners in models.items():
                slots = (second[test], owners[index[test]])
                np.add.at(views[name][0], slots, rows[test])
                np.add.at(views[name][1], slots, size[test])
    result = []
    for name, values in views.items():
        window = values[:, NOON:CLOSE + 5]
        require(np.array_equal(window.sum(axis=2), actual[:, NOON:CLOSE + 5].sum(axis=2)), "Lost work")
        peaks = window[0].max(axis=1)
        result.append(dict(policy=name, moved_symbols=int(np.count_nonzero(models.get(name, observed) != observed)),
                           max_worker_rows=int(window[0].sum(axis=0).max()),
                           p99_busiest_rows=int(np.quantile(peaks, .99, method="inverted_cdf")),
                           peak_rows=int(peaks.max()), peak_time=clock(NOON + int(peaks.argmax())),
                           rows_155000=int(values[0, 57000].max()), rows_160002=int(values[0, 57602].max()),
                           max_worker_bytes=int(window[1].sum(axis=0).max()), peak_bytes=int(window[1].max())))
    write("routing.csv", result)
    hot = []
    for i in np.argsort(-work[0], kind="stable"):
        hot.append(dict(symbol=symbols[i]["group"], worker=observed[i], day_records=work[0, i],
                        day_bytes=work[1, i], morning_records=morning[i], morning_assignment=by_morning[i]))
    write("symbol-load.csv", hot)
    write("workers.csv", [dict(worker=i, symbols=int((observed == i).sum()), records=actual[0, :, i].sum(),
                               bytes=actual[1, :, i].sum(), peak_rows=actual[0, :, i].max(),
                               wait_ns=worker["reader_backpressure_ns"], force_ns=worker["journal"]["force_ns"])
                          for i, worker in enumerate(report["workers"])])
    tails = []
    for period in (1, 10, 60, 300, 900):
        for scope in ("single_worker", "all_workers"):
            timeline = actual if scope == "single_worker" else actual.sum(axis=2, keepdims=True)
            running = np.cumsum(np.pad(timeline, ((0, 0), (1, 0), (0, 0))), axis=1)
            totals = running[:, period:] - running[:, :-period]
            start, worker = np.unravel_index(totals[1].argmax(), totals[1].shape)
            tails.append(dict(seconds=period, scope=scope, max_bytes=totals[1, start, worker],
                              start_et=clock(start), worker="all" if scope == "all_workers" else worker,
                              records_in_window=totals[0, start, worker]))
    write("tails.csv", tails)
    return dict(failed_worker=failed, top10_rows=int(sum(row["day_records"] for row in hot[:10])),
                top100_rows=int(sum(row["day_records"] for row in hot[:100])))


if __name__ == "__main__":
    report = json.loads((BASELINE / "report.json").read_text())
    audit = json.loads((BASELINE / "audit.json").read_text())
    daily = read("chains.csv")[0]
    source = report["source_message_counts"]
    require(int(daily["starts"]) == source["A"] + source["F"], "Start count")
    for key in ("D", "U", "X"):
        require(int(daily[key]) == source[key], key)
    require(int(daily["EC"]) == source["E"] + source["C"], "Execution count")
    require(all(int(row["valid"]) + int(row["skipped"]) == CLOSE - OPEN for row in read("depth.csv")), "Tick count")
    origins(report, audit)
    result = dict(cfa=verify_example(), **simulate(read("symbols.csv"), audit, report))
    Path("study.json").write_text(json.dumps(result, indent=2) + "\n")
