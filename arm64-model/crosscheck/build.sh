#!/bin/bash
# build.sh   (runs on the PC; builds both oracles on the build machine, in the volume w25-arm64cmp)
# One-time setup of that volume: fetch.py (in a container with network) puts Lean 4.36.0 and
# DeepMind's tree at a pinned commit there; the Lean 4.33.1 for our model lives in the volume `leanarm`.
# Everything here runs without network.
set -euo pipefail
export MSYS_NO_PATHCONV=1
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${REPO_ROOT:-$(cd "$HERE/../.." && pwd)}"
dk() { ${DOCKER:-docker} "$@"; }
# theirs: a package of its own on top of their `Arm64` library
(cd "$HERE/dmoracle" && tar -cf - .) | dk run --rm -i --network none --cpus 6 --cpu-shares 128 -m 10g -v w25-arm64cmp:/v fp-ubuntu24:py3 bash -c \
  'mkdir -p /v/dmoracle && cd /v/dmoracle && tar -x && export PATH=/v/lean-4.36.0-linux/bin:$PATH && lake build dm-oracle 2>&1 | grep -v "^✔" | tail -20'
# ours: the arm64-model folder, with this folder as a package on top of it
(cd "$HERE/../.." && tar -cf - arm64-model) | dk run --rm -i --network none --cpus 6 --cpu-shares 128 -m 10g -v leanarm:/opt/lean -v w25-arm64cmp:/v fp-ubuntu24:py3 bash -c \
  'rm -rf /v/ours && mkdir -p /v/ours && cd /v/ours && tar -x && export PATH=/opt/lean/lean-4.33.1-linux/bin:$PATH && cd arm64-model/crosscheck/ours && lake build a64-diff 2>&1 | grep -v "^✔" | tail -20'
