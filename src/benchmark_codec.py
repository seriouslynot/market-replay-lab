"""Full-speed codec A/B on the same audited funded window, including direct byte comparison."""
from pathlib import Path
import csv
import json
import os
import subprocess
import sys
import time
from check_worker_trials import LAB, WINDOWS, digest, metrics, require, source_totals, verify


def run(root, cache, classes, engine, name):
    label = 'middle'
    study = LAB / 'results/itch-worker-trials'
    evidence = json.loads((study / 'evidence.json').read_text())
    require(digest(study / 'routes.csv') == evidence['routes_sha256'], 'Routing table changed')
    for line in (study / 'cache-sha256.txt').read_text().splitlines():
        fingerprint, file = line.split()
        if file.startswith(label + '.') or file in ('index.csv', 'complete'):
            require(digest(cache / file) == fingerprint, file)
    dest = root/name
    dest.mkdir()
    data = dest/'journals'
    cp = os.pathsep.join([str(classes), str(engine)])
    command = ['java', '-Xms3g', '-Xmx9g', '-XX:+UseG1GC', '-Xlog:gc:file='+str(dest/'gc.log'),
               '-Ditch.shadow.sharedBatches=0', '-Ditch.shadow.sample='+str(dest/'allocation.jfr'),
               '-cp', cp, 'ItchWorkerTrial', str(cache), str(study/'routes.csv'), str(data),
               str(list(WINDOWS).index(label)), 'ORIGINAL']
    print(time.ctime(), name, 'start', flush=True)
    start, uptime = time.time(), time.monotonic()
    with (dest/'process.time').open('w') as f:
        subprocess.run(['/usr/bin/time', '-l', *command], stderr=f, check=True)
    wall, mono = time.time()-start, time.monotonic()-uptime
    require(abs(wall-mono)<2, 'Host sleep during measurement')
    report = verify(data, label, 'ORIGINAL', source_totals()[label])
    require(report['shared_batches'] == 0 and report['worker_allocated_bytes'] > 0, 'Invalid configuration')
    reference = evidence['results'][label+'-ORIGINAL']['first']
    for key in ['seed_orders', 'warm_updates', 'first_timed_ordinal', 'timed',
                'ending_checked', 'ending_excluded', 'lane_records']:
        require(report[key] == reference[key], 'Different '+key)
    for key in ['forces', 'records', 'postings']:
        require(report['timed_journal'][key] == reference['timed_journal'][key], key)
    files = [data/f'lane-{i}.journal' for i in range(16)]
    hashes = [digest(file) for file in files]
    require(hashes == evidence['checks'][label]['sha256']['ORIGINAL'], 'Journal hash mismatch')
    report.update(sha256=hashes, process_s=wall, monotonic_s=mono, journal_bytes=sum(p.stat().st_size for p in files))
    with (dest/'allocations.csv').open('w') as f:
        subprocess.run(['java', '-cp', cp, 'ItchAllocationSummary', str(dest/'allocation.jfr')], stdout=f, check=True)
    if name == 'after':
        for file in files:
            subprocess.run(['cmp', str(root/'before/journals'/file.name), str(file)], check=True)
        report['identical_files'] = len(files)
    (dest/'report.json').write_text(json.dumps(report, indent=2)+'\n')
    print(time.ctime(), name, 'verified', report['worker_allocated_bytes'], 'worker bytes', flush=True)
    if name == 'after':
        baseline = json.loads((root/'before/report.json').read_text())
        rows = []
        for policy, result in [('before', baseline), ('after', report)]:
            row = metrics(label, policy, result, baseline)
            row['worker_allocated_bytes'] = result['worker_allocated_bytes']
            row['worker_bytes_per_update'] = round(row['worker_allocated_bytes']/row['updates'], 2)
            row['process_s'] = round(result['process_s'], 3)
            rows.append(row)
        with (root/'metrics.csv').open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)


if __name__ == '__main__':
    require(sys.argv[5] in ('before','after'), 'Use before or after')
    run(*map(Path, sys.argv[1:5]), sys.argv[5])
