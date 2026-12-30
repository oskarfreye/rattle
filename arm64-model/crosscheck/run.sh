#!/bin/bash
# run.sh OUTDIR [diff.py gen options]   (runs on the PC; both models run in containers on the build machine)
# The two oracles are built already: /v/ours/.../a64-diff (ours) and /v/dmoracle/.../dm-oracle (theirs).
# Their code runs in a container without network. OURS_BIN may name another build of our model
# (plant.py uses it for the planted bugs).
set -euo pipefail
export MSYS_NO_PATHCONV=1 PYTHONUTF8=1
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${REPO_ROOT:-$(cd "$HERE/../.." && pwd)}"
OUT="$1"; shift
HW="$(cygpath -m "$HERE" 2>/dev/null || echo "$HERE")"
OW="$(cygpath -m "$OUT" 2>/dev/null || echo "$OUT")"
mkdir -p "$OUT"
python "$HW/diff.py" gen --out "$OW/cases.tsv" "$@"
cut -f3 "$OUT/cases.tsv" > "$OUT/in.txt"
dk() { ${DOCKER:-docker} run --rm -i --network none --cpus 2 --cpu-shares 128 -m 4g -v w25-arm64cmp:/v:ro fp-ubuntu24:py3 "$@"; }
OURS_BIN="${OURS_BIN:-/v/ours/arm64-model/crosscheck/ours/.lake/build/bin/a64-diff}"
# In pieces of 5,000 lines, each tried up to three times: a connection to the build machine that stays
# open for about three minutes is dropped (exit status 255), which cut a run of 207,000 lines short.
feed() {  # feed BIN IN OUT
  : > "$3"
  split -l 5000 -d -a 4 "$2" "$2.part."
  for part in "$2".part.*; do
    for try in 1 2 3; do
      if dk "$1" < "$part" > "$part.out"; then break; fi
      [ "$try" = 3 ] && { echo "piece $part failed three times" >&2; exit 2; }
    done
    cat "$part.out" >> "$3"
  done
  rm -f "$2".part.*
}
feed "$OURS_BIN" "$OUT/in.txt" "$OUT/ours.txt"
feed /v/dmoracle/.lake/build/bin/dm-oracle "$OUT/in.txt" "$OUT/theirs.txt"
python "$HW/diff.py" cmp "$OW/cases.tsv" "$OW/ours.txt" "$OW/theirs.txt" ${SHOW:+--show $SHOW} | tee "$OUT/report.txt" || true
# the logical immediates that their decoder refuses: run them again with immr cut to the element size
python "$HW/diff.py" canon "$OW/cases.tsv" "$OW/ours.txt" "$OW/theirs.txt" --out "$OW/canon" | tee -a "$OUT/report.txt"
if [ -s "$OUT/canon.in.txt" ]; then
  dk /v/dmoracle/.lake/build/bin/dm-oracle < "$OUT/canon.in.txt" > "$OUT/canon.theirs.txt"
  echo "-- same words with immr cut to the element size, theirs against our result for the original word:" | tee -a "$OUT/report.txt"
  python "$HW/diff.py" cmp "$OW/canon.cases.tsv" "$OW/canon.ours.txt" "$OW/canon.theirs.txt" --show 2 | tee -a "$OUT/report.txt" || true
fi
