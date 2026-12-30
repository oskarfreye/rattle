#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Replays the recorded processor runs in ../sample.tsv on the AnTT copy of the x86-64 model, and shows that the replay can fail.

    ANTT_HOME=/abs/path/to/antt python3 -I replay.py [--keep DIR]

1. every run must be proved by `refl` (the kernel computes the model);
2. the same runs with one result bit turned must all be refused;
3. each wrong rule that PLANTS lists, put into a copy of the model, must be refused by at least one run.
Nothing in the tree is changed: the work is done in a copy of x86-model. It takes about a minute without the build of antt.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ANTT = os.path.dirname(HERE)                  # x86-model/x86-compare/antt
MODEL = os.path.dirname(os.path.dirname(ANTT))  # x86-model

# (name, file below x86/antt/X86, [(text that must occur once, its wrong replacement), ...])
PLANTS = [
    ("a shift by zero sets the flags", "Insn/General/Shift.antt",
     [("  when (k != 0) (flags a (f a))\n", "  flags a (f a)\n")]),
    ("a 32-bit shift by zero sets the flags", "Insn/General/Shift.antt",
     [("  when (k != 0) (flags a (f a))\n", "  when (if k != 0 then true else Size-bits size == 32) (flags a (f a))\n"),
      ("shiftWithFlags count k f dst flags = do\n", "shiftWithFlags {size = size} count k f dst flags = do\n")]),
    ("a 32-bit write keeps the upper half", "Insn/ReadWrite.antt",
     [("setGpr g (if Size-bits sz <ᵇ 32 then Bits.splice old 0 v else Bits.zext 64 v)", "setGpr g (Bits.splice old 0 v)")]),
]


def lib_folder():
    home = os.environ.get("ANTT_HOME", "")
    if home and os.path.isdir(os.path.join(home, "lib", "native")):
        return os.path.join(home, "lib")
    link = os.path.join(MODEL, "antt.lib")
    if os.path.isdir(os.path.join(link, "native")):
        return os.path.realpath(link)
    sys.exit("ANTT_HOME must be the absolute path of a folder with lib/native and bin/antt (or target/release/antt)")


def antt_bin():
    home = os.environ.get("ANTT_HOME", "")
    for rel in ("bin/antt", "target/release/antt"):
        if home and os.access(os.path.join(home, rel), os.X_OK):
            return os.path.join(home, rel)
    return shutil.which("antt") or sys.exit("no antt: set ANTT_HOME")


def copy_model(into):
    dst = os.path.join(into, "x86-model")
    shutil.copytree(MODEL, dst, symlinks=True, ignore=shutil.ignore_patterns("antt.lib", ".lake", "build"))
    os.symlink(lib_folder(), os.path.join(dst, "antt.lib"))
    return os.path.join(dst, "x86-compare", "antt")


def generate(proj, tamper):
    cmd = [sys.executable, "-I", os.path.join(HERE, "gen_cases.py"), "--sample", os.path.join(ANTT, "sample.tsv"), "--amd",
           os.path.join(proj, "X86Compare", "Cases.antt")]
    out = subprocess.run(cmd + (["--tamper"] if tamper else []), capture_output=True, text=True, check=True).stdout
    return int(out.split()[0])


def check(proj):
    env = dict(os.environ, ANTT_CACHE_DIR=os.path.join(os.path.dirname(proj), "cache"))
    r = subprocess.run([antt_bin(), "check", "--step-limit", "200000000", "X86Compare"], cwd=proj, env=env,
                       capture_output=True, text=True)
    text = r.stdout + r.stderr
    return r.returncode, text, sorted(set(re.findall(r"in `(c\d+-\d+)`", text)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", default="")
    a = ap.parse_args()
    work = a.keep or tempfile.mkdtemp(prefix="x86antt-")
    os.makedirs(work, exist_ok=True)
    bad = []
    proj = copy_model(os.path.join(work, "plain"))
    n = generate(proj, False)
    rc, text, failed = check(proj)
    print(f"replay: {n} recorded runs, exit {rc}, {len(failed)} refused")
    if rc != 0 or failed:
        bad.append("the model does not do what the processor did")
        print(text[-3000:])
    proj = copy_model(os.path.join(work, "tamper"))
    generate(proj, True)
    rc, text, failed = check(proj)
    print(f"control, one result bit turned in every run: exit {rc}, {len(failed)} of {n} refused")
    if rc == 0 or len(failed) != n:
        bad.append("a changed result was not refused in every run")
    for number, (name, rel, edits) in enumerate(PLANTS):
        here = os.path.join(work, f"plant-{number}")
        proj = copy_model(here)
        path = os.path.join(os.path.dirname(os.path.dirname(proj)), "x86", "antt", "X86", rel)
        text0 = open(path, encoding="utf-8").read()
        if any(text0.count(old) != 1 for old, _ in edits):
            bad.append(f"the rule for '{name}' is not where this script looks")
            shutil.rmtree(here)
            continue
        for old, new in edits:
            text0 = text0.replace(old, new)
        open(path, "w", encoding="utf-8", newline="\n").write(text0)
        generate(proj, False)
        rc, text, failed = check(proj)
        print(f"plant, {name}: exit {rc}, {len(failed)} of {n} refused")
        if "not admitted in full" in text or not failed:
            bad.append(f"the planted rule '{name}' was not found")
        shutil.rmtree(here)
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)
    for b in bad:
        print("FAIL:", b)
    return 1 if bad else 0


sys.exit(main())
