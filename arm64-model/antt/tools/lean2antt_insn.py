#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Writes src/Insn.antt from ../../A64/Insn.lean: one constructor per `| name (args : Type)` line.

    python3 -I tools/lean2antt_insn.py          write src/Insn.antt
    python3 -I tools/lean2antt_insn.py --check  exit 1 if src/Insn.antt is not what the Lean file gives
"""
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent.parent
LEAN = HERE.parent / "A64" / "Insn.lean"
OUT = HERE / "src" / "Insn.antt"


def generate():
    src = LEAN.read_text(encoding="utf-8")
    out = ["-- Copyright 2026 Open Rattle contributors",
           "-- SPDX-License-Identifier: Apache-2.0", "",
           "-- Generated from A64/Insn.lean by tools/lean2antt_insn.py: do not edit by hand.",
           "-- A field `Fin n` of the Lean type is a native number below `n` here; `decode` makes only such numbers.",
           "from Prim.Native.Nat use ℕ", "from std.Bool use Bool", "", "pub data Instr : Type 0 where"]
    for m in re.finditer(r"^  \| (\w+)((?: \([^)]*\))*)\s*$", src, re.M):
        name, args = m.groups()
        parts = []
        for a in re.findall(r"\(([^)]*)\)", args):
            names, ty = a.split(":")
            parts += ["Bool" if ty.strip() == "Bool" else "ℕ"] * len(names.split())
        out.append(f"  {name} : {' → '.join(parts + ['Instr'])}")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    text = generate()
    if "--check" in sys.argv:
        sys.exit(0 if OUT.read_text(encoding="utf-8") == text else 1)
    OUT.write_text(text, encoding="utf-8", newline="\n")
