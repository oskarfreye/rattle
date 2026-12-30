#!/usr/bin/env bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# planted.sh COPY: plants the bug "IFMA is missing from the features that the processor level has to have", and requires that a
# program with `vpmadd52luq` is then refused. COPY is a disposable copy of the checkout (this script writes to it), and `bazel` has to
# build it. The bug is only caught if the proof about the instructions fails to build: without `avx512ifma` in `AVX512`, nothing
# says that the processor decodes `vpmadd52luq`, so no program that uses it can be proved. Exit 0 only if it is refused.
set -uo pipefail
[ $# = 1 ] && [ -d "$1/rattle" ] || { echo "usage: planted.sh COPY" >&2; exit 2; }
file="$1/rattle/compiler/backend/refinement/x86/specs/Subset.antt"

python3 -I - "$file" <<'PY' || { echo "FAIL  avx512ifma is not in the list of AVX512 exactly once"; exit 1; }
import sys
path = sys.argv[1]
text = open(path, encoding="utf-8").read()
old = "avx512vnni, avx512ifma, avx512vbmi, "
if text.count(old) != 1: sys.exit(1)
open(path, "w", encoding="utf-8", newline="\n").write(text.replace(old, "avx512vnni, avx512vbmi, "))
PY

report=$(cd "$1/rattle" && bazel test //compiler/backend/refinement/assembly:assembly_theory_test --test_output=errors 2>&1); status=$?
if [ $status != 0 ] && grep -q "FAILED TO BUILD" <<< "$report"; then
  echo "caught  no-ifma: a program with vpmadd52luq is refused (the theory of the instructions does not build)"
  exit 0
fi
echo "MISSED  no-ifma (status $status); got:"; tail -20 <<< "$report" | sed 's/^/        /'
exit 1
