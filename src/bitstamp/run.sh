#!/usr/bin/env bash
# Offline only. The working directory contains the private capture.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
engine="${ENGINE:?Set ENGINE to the java-trading-system checkout}"
libs="${LIBS:?Set LIBS to the directory containing the Jackson jars}"
pkg=engine-core/src/main/java/com/fredlin/trading/engine
test -s window.json
test -s "$engine/$pkg/EngineLimits.java"
minutes=${1:-8}
selection=${SELECTION:-}
out=${OUTPUT:-bench-$minutes}
mkdir -p "$out"
work=$(mktemp -d "$out/build-XXXXXXXX")
mkdir -p "$work"/{src,wide,stock}
cp "$engine/$pkg/"*.java "$work/src/"
git -C "$engine" rev-parse HEAD > engine-revision.txt
javac -encoding UTF-8 -cp "$libs/*" -d "$work/stock" "$work/src/"*.java "$here/L3Day.java"
python3 - "$work/src/EngineLimits.java" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1])
s=p.read_text()
for v in ['100_000_000L','1_000_000L']:
    assert s.count('= '+v+';')==1
    s=s.replace('= '+v+';','= Long.MAX_VALUE;')
p.write_text(s)
PY
javac -encoding UTF-8 -cp "$libs/*" -d "$work/wide" "$work/src/"*.java "$here/L3Day.java"
for build in probe wide stock; do
  classes=wide
  opts=-Dprobe=false
  if [[ "$build" == stock ]]; then classes=stock; fi
  if [[ "$build" == probe ]]; then opts=-Dprobe=true; fi
  /usr/bin/time -l java -Xms768m -Xmx4g "$opts" ${selection:+-Dselection="$selection"} -cp "$work/$classes:$libs/*" com.fredlin.trading.engine.L3Day "$minutes" 1 "$out/$build.json" > "$out/$build.log" 2> "$out/$build.time"
done
python3 "$here/summary.py" "$minutes" "$out"
