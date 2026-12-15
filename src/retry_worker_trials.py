"""Re-measure selected windows against audited journals. Keep only verified retry reports."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from check_worker_trials import WINDOWS, POLICIES, digest, require, verify


def retry(root, cp, destination, labels):
    checks = json.loads((root / 'checks.json').read_text())
    destination.mkdir()
    for label in labels:
        idx = list(WINDOWS).index(label)
        for policy in POLICIES[idx:] + POLICIES[:idx]:
            name = f'{label}-{policy}'
            print(time.ctime(), 'start', name, flush=True)
            output = destination / name
            output.mkdir()
            with tempfile.TemporaryDirectory(dir=destination) as scratch:
                data = Path(scratch) / 'data'
                command = ['java', '-Xms3g', '-Xmx9g', '-XX:+UseG1GC',
                           '-Xlog:gc:file=' + str(output / 'gc.log'), '-cp', cp, 'ItchWorkerTrial',
                           str(root / 'cache'), str(root / 'routes.csv'), str(data), str(idx), policy]
                started = time.time()
                steady = time.monotonic()
                with (output / 'process.time').open('w') as f:
                    subprocess.run(['/usr/bin/time', '-l', *command], stderr=f, check=True)
                mono = time.monotonic() - steady
                wall = time.time() - started
                observed = verify(data, label, policy, checks[label]['source_updates'])
                reference = json.loads((root / name / 'report.json').read_text())
                for field in ('seed_orders', 'first_timed_ordinal', 'warm_updates', 'timed',
                              'ending_checked', 'ending_excluded', 'lane_records'):
                    require(observed[field] == reference[field], f'{name} changed {field}')
                hashes = [digest(data / f'lane-{i}.journal') for i in range(16)]
                require(hashes == checks[label]['sha256'][policy], f'Journal difference in {name}')
                shutil.copyfile(data / 'report.json', output / 'report.json')
                (output / 'verification.json').write_text(json.dumps(dict(started=started, process_s=wall,
                    monotonic_s=mono, sha256=hashes, matched_reference=True), indent=2) + '\n')
                print(time.ctime(), name, 'verified', round(wall, 2), 's external,',
                      round(mono, 2), 's monotonic', flush=True)


if __name__ == '__main__':
    retry(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4:])
