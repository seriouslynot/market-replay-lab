"""Read the baseline journals with the new engine and compare with the prior audited window."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from check_worker_trials import LAB, audit_one, require


def audit(root, cp):
    before, after = [json.loads((root / k / 'report.json').read_text()) for k in ('before', 'after')]
    prior = json.loads((LAB / 'results/itch-worker-trials/evidence.json').read_text())['checks']['middle']
    require(before['sha256'] == after['sha256'] == prior['sha256']['ORIGINAL'], 'Journal hashes differ')
    require(after['identical_files'] == 16, 'Missing binary comparison')
    tasks = [(cp, root / 'before' / 'journals' / f'lane-{i}.journal', count)
             for i, count in enumerate(before['lane_records'])]
    columns = ['records', 'deposits', 'fills', 'symbols', 'iwm_replayed', 'iwm_postings', 'bytes']
    with ThreadPoolExecutor(max_workers=4) as pool:
        summary = dict(zip(columns, map(sum, zip(*pool.map(audit_one, tasks)))))
    require(summary == prior['audit_including_seed_and_tail'], 'Different recovery totals')
    summary.update(identical_streams=16, reader='optimized', writer='baseline')
    print(summary, flush=True)
    (root / 'recovery.json').write_text(json.dumps(summary, indent=2)+'\n')


if __name__ == '__main__':
    audit(Path(sys.argv[1]), sys.argv[2])
