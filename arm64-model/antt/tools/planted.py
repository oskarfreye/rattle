#!/usr/bin/env python3
# Copyright 2026 Rattle Foundation contributors
# SPDX-License-Identifier: Apache-2.0
"""Planted faults: each one changes a copy of `src/` in one small way that makes a statement false, and `antt check` must refuse the copy. First the
unchanged copy must be accepted, so that a refusal means the plant and nothing else.

    ANTT=/path/to/antt python3 -I tools/planted.py

Exit status 0 when the plain copy is accepted and every plant is refused (and the module named in the table is one of those with an error)."""
import os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
# (name, file, old, new, module that must be refused); a file starting with "+" is a module copied in from tools/plants/.
PLANTS = [
    ("the carry-in of addFlags is dropped", "src/Exec.antt", "ltb 18446744073709551615 (x + y + cin)", "ltb 18446744073709551615 (x + y)", "CasesEmu"),
    ("a byte of sum: add becomes sub", "src/SumCode.antt", "0x8b010000", "0xcb010000", None),
    ("a byte of sum: b.cs becomes b.cc", "src/SumCode.antt", "0x54000182", "0x54000183", None),
    ("ldp post-index does not write the stack pointer back", "src/Exec.antt",
     "(writeRegSP (ldpDone s rt rt2 (ldpAddr s rn idx imm)) rn (wadd (readRegSP s rn) (pairOffset imm)))", "(ldpDone s rt rt2 (ldpAddr s rn idx imm))", None),
    ("the statement says x19 is kept", "src/SumTheorem.antt", "pub r19 : r.regs 19 ≡ s.regs 21", "pub r19 : r.regs 19 ≡ s.regs 19", "SumTheorem"),
    ("the statement says the result is one more", "src/SumTheorem.antt", "pub result : r.regs 0 ≡ tri (s.regs 0) % 18446744073709551616",
     "pub result : r.regs 0 ≡ (tri (s.regs 0) + 1) % 18446744073709551616", "SumTheorem"),
    ("the calling convention is claimed for the faulty bytes of sum", "+PlantConv", None, None, "PlantConv"),
    ("the calling convention is claimed for the faulty bytes of largest", "+PlantLargestConv", None, None, "PlantLargestConv"),
    ("a line printed by symexec.py is changed: largest returns the wrong argument", "src/LargestSym.antt",
     "pub largest0R0 : (s : State) → largest0Hyp s → (largest0S18 s).regs 0 ≡ s.regs 0", "pub largest0R0 : (s : State) → largest0Hyp s → (largest0S18 s).regs 0 ≡ s.regs 1", "LargestSym"),
    ("the mended bytes of sum have the faulty save of x19 and x20 put back", "src/SumFixedCode.antt", "0xa93ed3b3", "0xa93fd3b3", "SumFixedProSym"),
    ("the mended bytes of largest have the faulty save of x19 and x20 put back", "src/LargestFixedCode.antt", "0xa93ed3b3", "0xa93fd3b3", "LargestFixedSym"),
    ("the SP alignment check of step is taken out: spFault is always false", "src/Step.antt", "spFault s i = cond (usesSp i) (not (eqb (s.sp % 16) 0)) false", "spFault s i = false", "SpAlign"),
    ("the SP alignment check forgets the load pair: usesSp ldp is false", "src/Step.antt", "usesSp (ldp rt rt2 rn idx imm) = isSp rn", "usesSp (ldp rt rt2 rn idx imm) = false", "SpAlign"),
    ("the SP alignment check asks for a multiple of 8 and not 16", "src/Step.antt", "not (eqb (s.sp % 16) 0)", "not (eqb (s.sp % 8) 0)", "SpAlign"),
    ("step does not run the check: stepChecked is stepInstr", "src/Step.antt", "cond (spFault s i) none (stepInstr s i)", "stepInstr s i", None),
    ("the premise that SP is a multiple of 16 is dropped from sum", "src/SumTheorem.antt", "pub align : s.sp % 16 ≡ 0", "pub align : 0 ≡ 0", "SumTheorem"),
    ("the premise that SP is a multiple of 16 is dropped from main", "src/Main42Theorem.antt", "pub align : s.sp % 16 ≡ 0", "pub align : 0 ≡ 0", "Main42Theorem"),
    ("the compare of largest is turned round in the words (b.cs becomes b.cc)", "src/LargestCode.antt", "0x54000062", "0x54000063", None),
]


def check(antt, tmp):
    done = subprocess.run([antt, "check", "--no-cache", "src"], cwd=tmp, capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr


def main():
    antt = os.environ.get("ANTT", "antt")
    bad = 0
    with tempfile.TemporaryDirectory() as base:
        root = os.path.join(base, "r")
        def fresh():
            # the project mounts ../../antt/lib, so the copy sits two folders down and `antt` beside it points at the real one
            shutil.rmtree(root, ignore_errors=True)
            os.makedirs(os.path.join(root, "arm64-model"))
            os.symlink(os.path.realpath(os.path.join(PROJECT, "..", "..", "antt")), os.path.join(root, "antt"))
            tmp = os.path.join(root, "arm64-model", "antt")
            shutil.copytree(PROJECT, tmp, ignore=shutil.ignore_patterns("programs", "tools"))
            return tmp
        tmp = fresh()
        rc, out = check(antt, tmp)
        print(("ok   " if rc == 0 else "FAIL ") + "the plain copy is accepted")
        if rc != 0:
            print(out[-800:]); return 1
        for name, f, old, new, module in PLANTS:
            tmp = fresh()
            if f.startswith("+"):
                shutil.copy(os.path.join(HERE, "plants", f[1:] + ".antt"), os.path.join(tmp, "src", f[1:] + ".antt"))
                with open(os.path.join(tmp, "src", "Lib.antt"), "a", encoding="utf-8", newline="\n") as l:
                    l.write("\npub mod " + f[1:] + "\n")
            else:
                p = os.path.join(tmp, f)
                s = open(p, encoding="utf-8").read()
                if old not in s:
                    print(f"FAIL {name}: the text to change is not in {f}"); bad += 1; continue
                open(p, "w", encoding="utf-8", newline="\n").write(s.replace(old, new))
            rc, out = check(antt, tmp)
            refused = rc != 0 and (module is None or any(l.startswith(f"src/{module}.antt") and "warning" not in l for l in out.splitlines()))
            print(("ok   " if refused else "FAIL ") + "refused: " + name)
            bad += not refused
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
