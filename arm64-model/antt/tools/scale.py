#!/usr/bin/env python3
# Copyright 2026 Rattle Foundation contributors
# SPDX-License-Identifier: Apache-2.0
"""How long do tools/symexec.py and `antt check` take for a straight function of N words? Writes a made-up function (a frame, N words of arithmetic,
the frame again, `ret`) into a copy of this project, runs the tools on it and prints the times.

    ANTT=antt python3 -I tools/scale.py SHAPE N [N ...]

SHAPE `chain`: x0 = x0 + x1, x1 = x1 + 1, ... in turn, so the value of x0 is a sum of N/2 terms and grows with N.
SHAPE `fib`: x0 = x0 + x1, x1 = x1 + 1, x2 = x0 - x1, x0 = x0 + x2, ... in turn: every value is used twice, so a value written out in the entry registers doubles every
four words. This is the worst case; real code that computes a number like that has the same problem in its own specification.
SHAPE `flat`: every word writes a register from a constant or from an argument, so every value stays small.
Nothing here is kept: the copy is deleted, and the numbers are the answer."""
import os, re, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)


def words(shape, n):
    out = [0xA9BF7BFD, 0x910003FD]  # stp x29, x30, [sp, #-16]!  /  mov x29, sp
    for i in range(n):
        if shape == "fib":
            out.append([0x8B010000, 0x91000421, 0xCB010002, 0x8B020000][i % 4])
        elif shape == "chain":
            out.append([0x8B010000, 0x91000421][i % 2])  # add x0,x0,x1 / add x1,x1,#1: x0 collects the sum of N/2 values that grow
        else:
            r = 3 + i % 20
            out.append(0xD2800000 | (i % 60000) << 5 | r if i % 2 == 0 else 0x91000400 | (i % 4000) << 10 | 1 << 5 | r)  # movz xr,#i / add xr,x1,#i
    out += [0xA8C17BFD, 0xD65F03C0]  # ldp x29, x30, [sp], #16  /  ret
    return out


def main(argv):
    shape, sizes = argv[0], [int(a) for a in argv[1:]]
    antt = os.environ.get("ANTT", "antt")
    print(f"{'shape':6} {'words':>6} {'symexec s':>10} {'lines':>8} {'KiB':>7} {'antt check s, alone':>13} {'antt, whole project s':>22}")
    for n in sizes:
        with tempfile.TemporaryDirectory() as tmp:
            proj = os.path.join(tmp, "arm64-model", "antt")  # the project mounts ../../antt/lib: `antt` beside the copy points at the real one
            os.makedirs(os.path.dirname(proj))
            os.symlink(os.path.realpath(os.path.join(PROJECT, "..", "..", "antt")), os.path.join(tmp, "antt"))
            shutil.copytree(PROJECT, proj, ignore=shutil.ignore_patterns("__pycache__", "programs"))
            w = words(shape, n)
            src = os.path.join(proj, "src")
            with open(os.path.join(src, "ScaleCode.antt"), "w", encoding="utf-8", newline="\n") as f:
                f.write("-- made by tools/scale.py\nfrom Prim.Native.Nat use ℕ\nfrom std.List use List, [], ◌∷◌\n\nabbrev pub scaleCodeWords : List ℕ\n"
                        "scaleCodeWords = [ " + ", ".join(f"{x:#010x}" for x in w) + " ]\n")
            subprocess.run([sys.executable, "-I", os.path.join(proj, "tools", "gen_straight.py"), os.path.join(src, "ScaleCode.antt"), "scaleCodeWords",
                            os.path.join(src, "ScaleStraight.antt")], check=True, capture_output=True)
            t0 = time.time()
            done = subprocess.run([sys.executable, "-I", os.path.join(proj, "tools", "symexec.py"), os.path.join(src, "ScaleCode.antt"), "scaleCodeWords",
                                   "ScaleStraight", "scale", os.path.join(src, "ScaleSym.antt")], capture_output=True, text=True)
            t_sym = time.time() - t0
            if done.returncode:
                print(n, "symexec failed, status", done.returncode, ":", (done.stdout + done.stderr)[-400:])
                continue
            lib = os.path.join(src, "Lib.antt")
            base = open(lib, encoding="utf-8").read()
            t_base = 1e9
            for _ in range(3):
                t1 = time.time()
                subprocess.run([antt, "check", "--no-cache", src], capture_output=True, text=True, cwd=proj)
                t_base = min(t_base, time.time() - t1)
            open(lib, "w", encoding="utf-8", newline="\n").write(base.rstrip("\n") + "\npub mod ScaleCode\npub mod ScaleStraight\npub mod ScaleSym\n")
            t_all = 1e9
            for _ in range(2):
                t2 = time.time()
                chk = subprocess.run([antt, "check", "--no-cache", src], capture_output=True, text=True, cwd=proj)
                t_all = min(t_all, time.time() - t2)
            m = re.search(r"ScaleSym.antt: (\d+) declaration\(s\) admitted, (\d+) rejected", chk.stdout + chk.stderr)
            size = os.path.getsize(os.path.join(src, "ScaleSym.antt"))
            lines = sum(1 for _ in open(os.path.join(src, "ScaleSym.antt"), encoding="utf-8"))
            ok = "ok" if m and m.group(2) == "0" else "REFUSED/FAILED: " + " | ".join(l[:260] for l in (chk.stdout + chk.stderr).splitlines() if "ScaleSym" in l and "warning" not in l)[:700]
            print(f"{shape:6} {n:6} {t_sym:10.2f} {lines:8} {size / 1024:7.0f} {t_all - t_base:13.2f} {t_all:22.2f}  {ok}", flush=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
