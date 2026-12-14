"""Measure independent archive blocks in memory. Never modifies the source journals."""
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import zlib

BLOCK_BYTES = 8 * 1024 * 1024


def measure(file):
    original = compressed = blocks = 0
    with file.open("rb") as stream:
        while block := stream.read(BLOCK_BYTES):
            encoded = zlib.compress(block, level=1)
            if zlib.decompress(encoded) != block:
                raise ValueError(f"Round trip failed in {file.name}, block {blocks}")
            original += len(block)
            compressed += len(encoded)
            blocks += 1
    print(file.name, original, compressed, flush=True)
    return file.name, blocks, original, compressed


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    files = [directory / f"worker-{i}.journal" for i in range(8)]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(measure, files))
    if sum(row[2] for row in results) != 82521424051:
        raise ValueError("Unexpected total size for the funded session")
    with Path("archive.csv").open("w", newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(["file", "blocks", "original_bytes", "compressed_bytes", "zlib_version"])
        for row in results:
            writer.writerow([*row, zlib.ZLIB_RUNTIME_VERSION])
