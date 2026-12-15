"""Count journal lines by inclusive ITCH ordinal using the previously audited, sorted shards."""
import csv
import sys
from pathlib import Path


def after(f, ordinal):
    """Byte offset of the first complete line whose source ordinal exceeds the cutoff."""
    lo, hi = 0, f.seek(0, 2)
    while lo < hi:
        mid = (lo + hi) // 2
        # Both bounds are row boundaries. Locate the beginning of the row containing mid.
        start = max(lo, mid - 512)
        while True:
            f.seek(start)
            pos = f.read(mid - start).rfind(b'\n')
            if pos >= 0 or start == lo:
                break
            start = max(lo, start - 512)
        f.seek(start + pos + 1)
        offset = f.tell()
        if int(f.readline().split(b'\t', 3)[2]) <= ordinal:
            lo = f.tell()
        else:
            hi = offset
    return lo


def measure(folder, out):
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(['worker', 'after_frame', 'through_frame', 'records', 'bytes'])
    for i in range(8):
        with (folder / f'worker-{i}.journal').open('rb') as f:
            start = after(f, 700_000_000)
            for end_frame in range(720_000_000, 840_000_001, 20_000_000):
                stop = after(f, end_frame)
                f.seek(start)
                count = 0
                while f.tell() < stop:
                    buf = f.read(min(4 << 20, stop - f.tell()))
                    if not buf:
                        raise EOFError('Truncated journal')
                    count += buf.count(b'\n')
                writer.writerow([i, end_frame - 20_000_000, end_frame, count, stop - start])
                start = stop


if __name__ == '__main__':
    measure(Path(sys.argv[1]), sys.stdout)
