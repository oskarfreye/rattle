#!/usr/bin/env bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# rustc, as cargo calls it for audit.sh. A crate that AUDIT_CRATES names writes its LLVM IR to AUDIT_DIR/CRATE.ll beside its
# metadata. Each other library makes its IR too and throws it away: rustc says in the metadata of a crate for which it
# made code alone what that code holds, and without that the IR of those that use the crate would hold a copy of it.
set -u
crate=
for ((i = 1; i < $#; i++)); do
  [[ ${!i} != --crate-name ]] || { next=$((i + 1)); crate=${!next//_/-}; }
done
if [[ " $AUDIT_CRATES " == *" ${crate:-none} "* ]]; then
  set -- "$@" --emit=llvm-ir="$AUDIT_DIR/$crate.ll" -C symbol-mangling-version=v0
elif [[ " $* " == *" --emit=dep-info,metadata "* ]]; then
  set -- "$@" --emit=llvm-ir=/dev/null
fi
exec "$@"
