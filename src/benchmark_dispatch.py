"""Compare fixed and shared buffer credits on the same audited trading-core inputs."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from check_worker_trials import LAB, WINDOWS, digest, metrics, require, verify, source_totals


def benchmark(cache, cp, out, label):
    study = LAB / 'results/itch-worker-trials'
    archive = json.loads((study/'evidence.json').read_text())
    reference = archive['results'][label+'-ORIGINAL']['first']
    target = archive['checks'][label]['sha256']['ORIGINAL']
    require(digest(study / 'routes.csv') == archive['routes_sha256'], 'Invalid routing')
    for line in (study / 'cache-sha256.txt').read_text().splitlines():
        fingerprint, file = line.split()
        if file.startswith(label+'.') or file in ('index.csv','complete'):
            require(digest(cache/file) == fingerprint, file)
    expected = source_totals()[label]
    out.mkdir()
    rows = []
    for budget in (0, 64):
        name = 'shared' if budget else 'fixed'
        dest = out/name
        dest.mkdir()
        with tempfile.TemporaryDirectory(dir=out) as scratch:
            data = Path(scratch) / 'run'
            command = ['java', '-Xms3g', '-Xmx9g', '-XX:+UseG1GC', '-Xlog:gc:file='+str(dest/'gc.log'),
                       '-Ditch.shadow.sharedBatches='+str(budget),
                       '-Ditch.shadow.sample='+str(dest/'allocation.jfr'), '-cp', cp,
                       'ItchWorkerTrial', str(cache), str(study/'routes.csv'), str(data),
                       str(list(WINDOWS).index(label)), 'ORIGINAL']
            print(time.ctime(), name, 'start', flush=True)
            wall, mono = time.time(), time.monotonic()
            with (dest/'process.time').open('w') as f:
                subprocess.run(['/usr/bin/time', '-l', *command], stderr=f, check=True)
            mono = time.monotonic()-mono
            wall = time.time()-wall
            require(abs(wall-mono)<2, 'Host sleep during measurement')
            report = verify(data, label, 'ORIGINAL', expected)
            require(report['shared_batches'] == budget, 'Wrong buffer policy')
            for key in ['seed_orders','warm_updates','first_timed_ordinal','timed',
                        'ending_checked','ending_excluded','lane_records']:
                require(report[key] == reference[key], 'Different '+key)
            for key in ['forces','records','postings']:
                require(report['timed_journal'][key] == reference['timed_journal'][key], key)
            hashes = [digest(data / f'lane-{i}.journal') for i in range(16)]
            require(hashes == target, 'Journal difference')
            report.update(sha256=hashes, process_s=wall, monotonic_s=mono)
            (dest/'report.json').write_text(json.dumps(report,indent=2)+'\n')
            if not budget:
                baseline = report
            row = metrics(label, name, report, baseline)
            workers = report['workers']
            row.update(tail_s=round(report['tail_ns']/1e9,4), peak_shared=report['peak_shared_batches'],
                       loans=sum(w['loans'] for w in workers), stalls=sum(w['stalls'] for w in workers),
                       mean_input_wait_s=round(sum(w['wait_for_input_ns'] for w in workers)/8e9,4))
            rows.append(row)
            print(time.ctime(), name, 'verified', row, flush=True)
    with (out/'metrics.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


if __name__ == '__main__':
    benchmark(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4])
