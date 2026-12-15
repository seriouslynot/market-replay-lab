"""Align the two unpaced archive scans by source ordinal. Requires Python 3.9+."""
import csv
import json
import re
import sys
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / 'itch-funded-day'


def read(folder, name):
    with (folder / name).open() as f:
        return list(csv.DictReader(f))


def data(folder, name):
    return json.loads((folder / name).read_text())


def samples(folder):
    gc = (folder / 'gc.log').read_text()
    pauses = [(float(t), float(ms) / 1000) for t, ms in re.findall(
        r'^\[([\d.]+)s\].*?Pause .*? ([\d.]+)ms$', gc, re.M)]
    return pauses, read(folder, 'resources.csv')


def telemetry(pauses, resources, start, end):
    # GC entries record completion. Clip each duration to the intersection with the interval.
    gc = sum(max(0, min(t, end) - max(t - seconds, start)) for t, seconds in pauses)
    rows = [r for r in resources if start < float(r['elapsed_s']) <= end]
    def avg(k, divisor=1):
        return round(mean(float(r[k]) for r in rows) / divisor, 3)
    return dict(seconds=round(end - start, 3), gc_s=round(gc, 3), samples=len(rows),
                java_cores=avg('java_cpu_pct', 100), tree_rss_gib=avg('process_tree_rss_kib', 1048576),
                host_compressed_gib=avg('system_compressor_mib', 1024),
                host_swap_used_gib=avg('system_swap_used_mib', 1024))


def check_runs():
    a, b = [data(p, 'report.json') for p in (OLD, HERE)]
    for key in ('counts', 'source_message_counts', 'source_book_updates', 'symbols', 'frames_scanned',
                'source_last_time_et', 'journal_force_batch_records', 'matching_workers',
                'terminal_order_evict_threshold', 'external_decoder_threads'):
        if a[key] != b[key]:
            raise ValueError(key)
    for folder in (OLD, HERE):
        report = data(folder, 'report.json')
        audit = data(folder, 'audit.json')
        if report['status'] != 'PASS' or report['full_file_verified'] != 1 or audit['status'] != 'PASS':
            raise ValueError(folder)
        checkpoints = read(HERE, 'checkpoints.csv')
        log = (folder / 'full.log').read_text().splitlines()
        points = [dict(pair.split('=') for pair in s.split()) for s in log if s.startswith('frames=')]
        points.append(dict(frames=report['frames_scanned'], updates=report['source_book_updates'],
                           source_time_et=report['source_last_time_et'],
                           elapsed_s=report['wall_ns_scan_and_matching'] / 1e9))
        time_key = 'baseline_s' if folder == OLD else 'optimized_s'
        if len(points) != len(checkpoints):
            raise ValueError('Missing checkpoint')
        for x, y in zip(points, checkpoints):
            if (int(x['frames']) != int(y['frames']) or x['source_time_et'] != y['source_time_et']
                    or int(x['updates']) != int(y['book_updates']) or float(x['elapsed_s']) != float(y[time_key])):
                raise ValueError(x)
    if (HERE / 'journal-sha256.txt').read_text() != (HERE.parent / 'itch-load-study/journal-sha256.txt').read_text():
        raise ValueError('Digest lists differ')


def compare():
    check_runs()
    by_frame = {int(r['frames']) // 1_000_000: r for r in read(HERE, 'checkpoints.csv')}
    shards = read(HERE, 'shards.csv')
    sources = {label: samples(path) for label, path in [('baseline', OLD), ('optimized', HERE)]}
    for left, right in [(700, 740), (740, 780), (780, 800), (800, 820), (820, 840)]:
        a, b = by_frame[left], by_frame[right]
        workload = [r for r in shards if int(r['after_frame']) >= left * 10**6
                    and int(r['through_frame']) <= right * 10**6]
        counts = [sum(int(r['records']) for r in workload if int(r['worker']) == i) for i in range(8)]
        if min(counts) <= 0 or len(workload) != 8 * (right - left) // 20:
            raise ValueError('Shard coverage')
        out = dict(from_et=a['source_time_et'], to_et=b['source_time_et'],
                   book_updates=int(b['book_updates']) - int(a['book_updates']),
                   journal_rows=sum(counts), journal_bytes=sum(int(r['bytes']) for r in workload),
                   busiest_by_rows=counts.index(max(counts)), worker7_rows=counts[7],
                   max_to_mean_rows=round(max(counts) / mean(counts), 3))
        for label, pair in sources.items():
            start, end = (float(x[label + '_s']) for x in (a, b))
            out.update({label + '_' + k: v for k, v in telemetry(*pair, start, end).items()})
        yield out


if __name__ == '__main__':
    rows = list(compare())
    writer = csv.DictWriter(sys.stdout, fieldnames=rows[0], lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
