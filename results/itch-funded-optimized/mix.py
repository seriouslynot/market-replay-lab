"""Summarize the one-based local OrderLife message-type index, without publishing raw ITCH."""
import csv
import sys
from pathlib import Path

with Path(sys.argv[1]).open('rb') as f, Path(__file__).with_name('late-session.csv').open() as table:
    writer = csv.writer(sys.stdout, lineterminator='\n')
    types = 'AFDXUEC'
    writer.writerow(['from_et', 'to_et', *types])
    for r, left, right in zip(csv.DictReader(table), (700, 740, 780, 800, 820), (740, 780, 800, 820, 840)):
        f.seek(left * 10**6 + 1)
        block = f.read((right - left) * 10**6)
        counts = [block.count(k.encode()) for k in types]
        if len(block) != (right - left) * 10**6 or sum(counts) != int(r['book_updates']):
            raise ValueError('Source index differs from the checkpoint counts')
        writer.writerow([r['from_et'], r['to_et'], *counts])
