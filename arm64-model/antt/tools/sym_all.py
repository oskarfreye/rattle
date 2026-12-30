#!/usr/bin/env python3
# Copyright 2026 Rattle Foundation contributors
# SPDX-License-Identifier: Apache-2.0
"""Writes (or with --check, compares) the modules that tools/symexec.py prints for the functions of this folder:

    python3 -I tools/sym_all.py [--check]

The four lines of JOBS are all a person gives for `add`, the two halves of `sum` that are straight code, and `largest`: where the words are, where a path
starts and stops, which way a branch is assumed to go, and for the half that starts inside the loop what the registers and stack slots hold there."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
JOBS = [
    ["SumCode", "sumCodeWords", "SumStraight", "pro", "ProSym", "--entry", "0", "--last", "36", "--stop", "14", "--assume", "2:taken"],
    ["SumCode", "sumCodeWords", "SumStraight", "exit", "ExitSym", "--entry", "14", "--last", "36", "--assume", "16:taken",
     "--reg", "29=sp+208", "--slot", "200=?c21", "--slot", "208=?c22", "--slot", "216=?c30"],
    ["SumCode", "sumCodeWords", "SumStraight", "pass", "PassSym", "--entry", "14", "--last", "49", "--stop", "14", "--assume", "16:not", "--assume", "39:taken"],
    ["LargestCode", "largestCodeWords", "LargestStraight", "largest", "LargestSym", "--assume", "2:taken"],
    ["LargestFixedCode", "largestFixedCodeWords", "LargestFixedStraight", "largestFixed", "LargestFixedSym", "--assume", "2:taken"],
    ["SumFixedCode", "sumFixedCodeWords", "SumFixedStraight", "fixedPro", "SumFixedProSym", "--entry", "0", "--last", "36", "--stop", "14", "--assume", "2:taken"],
    ["SumFixedCode", "sumFixedCodeWords", "SumFixedStraight", "fixedPass", "SumFixedPassSym", "--entry", "14", "--last", "49", "--stop", "14", "--assume", "16:not", "--assume", "39:taken"],
    ["SumFixedCode", "sumFixedCodeWords", "SumFixedStraight", "fixedExit", "SumFixedExitSym", "--entry", "14", "--last", "36", "--assume", "16:taken",
     "--reg", "29=sp+208", "--slot", "168=?c21", "--slot", "176=?c22", "--slot", "184=?c19", "--slot", "192=?c20", "--slot", "208=?c29", "--slot", "216=?c30"],
]

status = 0
for job in JOBS:
    args = [sys.executable, "-I", os.path.join(HERE, "symexec.py"), os.path.join(SRC, job[0] + ".antt"), job[1], job[2], job[3],
            os.path.join(SRC, job[4] + ".antt")] + job[5:] + sys.argv[1:]
    status |= subprocess.run(args).returncode
sys.exit(status)
