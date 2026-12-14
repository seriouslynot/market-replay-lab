"""Run one JVM benchmark and sample its own process tree on macOS."""
import csv
import os
from pathlib import Path
import re
import subprocess
import sys
import time

log, samples = map(Path, sys.argv[1:3])
command = sys.argv[3:]
env = os.environ.copy()
started = time.monotonic()
fields = ("elapsed_s", "java_cpu_pct", "java_rss_kib", "decoder_cpu_pct", "decoder_rss_kib",
          "process_tree_rss_kib", "system_compressor_mib", "system_swap_used_mib")
previous_size = 0

def get(command):
    return subprocess.run(command, text=True, capture_output=True, check=True).stdout

def host_memory():
    state = get(["/usr/bin/vm_stat"])
    page_size = int(re.search(r"page size of (\d+) bytes", state)[1])
    pages = int(re.search(r"Pages occupied by compressor:\s*(\d+)", state)[1])
    swap = re.search(r"used\s*=\s*([\d.]+)([KMG])", get(["/usr/sbin/sysctl", "-n", "vm.swapusage"]))
    return pages * page_size / 1048576, float(swap[1]) * {"K": 1/1024,"M":1,"G":1024}[swap[2]] if swap else ""

def capture(root):
    entries = [line.split(maxsplit=4) for line in get(
        ["/bin/ps", "-ax", "-o", "pid=,ppid=,pcpu=,rss=,comm="]).splitlines()]
    pids = {root}
    while True:
        linked = pids | {int(v[0]) for v in entries if int(v[1]) in pids}
        if pids == linked:
            break
        pids = linked
    own = [v for v in entries if int(v[0]) in pids]
    java_ids = {int(v[0]) for v in own if Path(v[4]).name == "java"}
    java = [v for v in own if int(v[0]) in java_ids]
    children = [v for v in own if int(v[0]) not in java_ids|{root}]
    compressor, swap = host_memory()
    return [round(time.monotonic()-started, 3),
            sum(float(v[2]) for v in java), sum(int(v[3]) for v in java),
            sum(float(v[2]) for v in children), sum(int(v[3]) for v in children),
            sum(int(v[3]) for v in own), round(compressor,2), swap]

with log.open("wb") as out, samples.open("w", encoding="utf-8", newline="") as measurement:
    writer = csv.writer(measurement)
    writer.writerow(fields)
    with subprocess.Popen(["/usr/bin/time", "-lp", *command], stdout=out, stderr=subprocess.STDOUT, env=env) as run:
        while run.poll() is None:
            try:
                writer.writerow(capture(run.pid))
                measurement.flush()
            except (OSError, subprocess.SubprocessError, AttributeError, ValueError) as exc:
                print(f"Sampling error: {exc}",file=sys.stderr,flush=True)
            try:
                run.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            with log.open("rb") as f:
                f.seek(previous_size)
                sys.stdout.write(f.read().decode("utf-8",errors="replace"))
                sys.stdout.flush()
                previous_size = f.tell()
        raise SystemExit(run.returncode)
