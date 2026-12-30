#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Checks that the Lean model and the AnTT copy stop on the same words when SP is not a multiple of 16:

    python3 -I tools/sp_tie.py

`baseOf` in A64/Exec.lean and `usesSp` in src/Step.antt each list the forms that load or store through a base register, and which field of the form is the
base. The two lists must name the same forms with the same field. Every such form must also be a constructor of Insn.lean. Exit status 1 if not."""
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent.parent
lean = (HERE.parent / "A64" / "Exec.lean").read_text(encoding="utf-8")
antt = (HERE / "src" / "Step.antt").read_text(encoding="utf-8")
insn = (HERE.parent / "A64" / "Insn.lean").read_text(encoding="utf-8")

block = re.search(r"def baseOf : Instr → Option \(Fin 32\)\n(.*?)\n  \| _ => none", lean, re.S)
if not block:
    sys.exit("baseOf not found in A64/Exec.lean")
lean_forms = {}
for name, args in re.findall(r"\.(\w+)((?: [\w_]+)*)", block.group(1)):
    fields = args.split()
    if "rn" not in fields:
        sys.exit(f"baseOf: {name} has no field rn")
    lean_forms[name] = (len(fields), fields.index("rn"))
antt_forms = {}
for name, args in re.findall(r"^usesSp \((\w+)([^)]*)\) = isSp rn$", antt, re.M):
    fields = args.split()
    antt_forms[name] = (len(fields), fields.index("rn"))
ctors = {m.group(1): sum(len(a.split(":")[0].split()) for a in re.findall(r"\(([^)]*)\)", m.group(2)))
         for m in re.finditer(r"^  \| (\w+)((?: \([^)]*\))*)\s*$", insn, re.M)}
bad = 0
for n in sorted(set(lean_forms) | set(antt_forms)):
    if lean_forms.get(n) != antt_forms.get(n):
        print(f"DIFFERS {n}: Lean {lean_forms.get(n)}, AnTT {antt_forms.get(n)}")
        bad += 1
    if n in lean_forms and ctors.get(n) != lean_forms[n][0]:
        print(f"ARITY {n}: Insn.lean has {ctors.get(n)} fields, baseOf writes {lean_forms[n][0]}")
        bad += 1
print(("FAIL" if bad else "ok") + f": {len(lean_forms)} forms with a base register in baseOf, {len(antt_forms)} in usesSp")
sys.exit(1 if bad else 0)
