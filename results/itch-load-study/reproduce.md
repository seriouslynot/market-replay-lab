# Reproduce the December 10 journal study

The sample is Nasdaq `S121025-v50.txt.gz`. [Recorded archive digest and code revisions](../itch-funded-day/summary.json) · [Study and limits](README.md)

## Redraw the figures from published data

Use Python 3.10+, NumPy 1.22+ and Matplotlib 3.6+. From the repository root, run `python3 results/itch-load-study/plot.py`. This writes the two PNGs beside the script. The plots need only the aggregate CSV files.

## Check the inputs

The full analysis needs the original archive, the eight local worker journals and several GiB of free scratch space. The analysis reads the journals without modifying them. To produce a new set, use the [funded run and audit](../../docs/itch-ledger-replay.md#full-session-with-sharded-journals) in a fresh directory. A new full run alone writes about 77 GiB. The scripts check this specific session, symbol assignment, byte counts and example order. The timing fields in `workers.csv` come from the original [report](../itch-funded-day/report.json). The per-worker row and byte checks use its [audit](../itch-funded-day/audit.json). New measurements require a separate report and audit.

Run in Bash from the repository root on macOS with JDK 21 and rapidgzip. Adjust absolute paths to existing inputs. Check the archive hash against `archive_sha256` before scanning. The journal hash check applies to the original files. A differing file requires investigation before treating the run as identical.

```bash
set -e -o pipefail
LAB="$PWD"
STUDY="$LAB/results/itch-load-study"
DAY="$LAB/data/funded-day"
SMOKE="$LAB/data/funded-smoke"
ITCH_ARCHIVE="$HOME/Downloads/S121025-v50.txt.gz"
DIGEST=$(python3 -c 'import json; print(json.load(open("results/itch-funded-day/summary.json"))["archive_sha256"])')
printf '%s  %s\n' "$DIGEST" "$ITCH_ARCHIVE" | shasum -a 256 -c -
(cd "$DAY" && shasum -a 256 -c "$STUDY/journal-sha256.txt")
```

For the optional prefix comparison, use the same archive, engine build and revision label as the full run. With the classes and `ENGINE_JAR` from the funded setup, generate a short run only if one is needed. Use a fresh output path. The short run uses four workers and no weight file.

```bash
ENGINE_REVISION=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["engine_revision"])' "$DAY/report.json")
java -Xmx3g -Ditch.shadow.journalBatch=4096 -cp ".build:$ENGINE_JAR" ItchShadowDay \
  "$ITCH_ARCHIVE" "$SMOKE" "$ENGINE_REVISION" 4 256 rapidgzip 6 04:05:00
```

## Recompute in a fresh directory

```bash
CHECK=$(mktemp -d)
echo "$CHECK"
cd "$CHECK"
javac -d . "$LAB/src/ItchHistory.java" "$STUDY/OrderLife.java" "$STUDY/JournalLoad.java"
rapidgzip -d -c --verify -P 6 -- "$ITCH_ARCHIVE" | java -Xmx3g OrderLife
java -Xmx2500m -XX:ActiveProcessorCount=6 JournalLoad "$DAY"
python3 "$STUDY/study.py"
python3 "$STUDY/archive_probe.py" "$DAY"
# Optional when both runs are available
python3 "$STUDY/prefix_check.py" "$SMOKE" "$DAY"
cp "$STUDY/plot.py" .
python3 plot.py
for file in *.csv *.json; do
  if [ -f "$STUDY/$file" ]; then cmp "$file" "$STUDY/$file"; fi
done
```

- `OrderLife` reads frames in wire order. Its type index is one-based. The offset table maps exchange seconds to the first ordinal in or after each second. The age columns in `chains.csv` count deletions strictly below each threshold, cumulatively. The two single-second samples and the pre-close subset overlap the period rows.
- `JournalLoad` assigns every local command to the source ordinal in the journal envelope. Suspension, repair and end-of-run checks can produce multiple commands at one ordinal. Reported byte counts include envelopes and line endings. Source seconds measure attributed work, independent of physical write time.
- `study.py` checks counts, traces the CFA chain and models alternative routing with the same per-second rows and bytes. P99 uses the inverse empirical CDF of the busiest worker in each source second, including ties. Prices in `cfa-minutes.csv` are integers in units of USD 0.0001. Quantities are shares.
- `archive_probe.py` compares every decompressed 8 MiB block with its input and keeps only aggregate sizes. The published run used zlib 1.2.12 at level 1. Library versions may change compressed sizes.
- `prefix_check.py` compares ordered SHA-256 digests by symbol and validates the extra pairs of test deposits at the end of the short run. Its cutoff is exclusive in exchange time.

Keep `types.bin`, `offsets.bin`, `load-*.bin`, `cfa-*.tsv`, `example.csv`, the source archive and all worker journals local. They contain source-level or run-level detail. The published files contain summaries, hashes, analysis code and figures.
