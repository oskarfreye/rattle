#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Keeps a few recorded runs in a file small enough to live in the tree, so that CI can replay them every time.

    python3 -I sample.py FORMS RECORDS OUT [--seed 1] [--count 200] [--must FILE]

One run of a form of each group (the first two words of its name) comes first, then the runs in --must (lines "LINE INPUT", the
runs that caught a planted rule), then random runs up to --count. The same seed and recording give the same file. OUT has one
line for each run: line, input, name, bytes, fault, state before and state after as hex.
"""
import argparse
import random
import struct

STATE = 920
RECORD = 8 + 2 * STATE


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("forms"); ap.add_argument("records"); ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=200)
    ap.add_argument("--must", default="")
    a = ap.parse_args()
    forms = open(a.forms, encoding="utf-8").read().split("\n")
    data = open(a.records, "rb").read()
    n = (len(data) - 32) // RECORD
    where, seen = {}, {}
    for i in range(n):
        line, _ = struct.unpack_from("<II", data, 32 + i * RECORD)
        k = seen.get(line, 0); seen[line] = k + 1
        where[(line, k)] = i
    rng = random.Random(a.seed)
    groups = {}
    for (line, k) in sorted(where):
        groups.setdefault(" ".join(forms[line].split("\t")[0].split()[:2]), []).append((line, k))
    chosen = [rng.choice(groups[g]) for g in sorted(groups)]
    if a.must:
        for row in open(a.must, encoding="utf-8").read().split("\n"):
            if row.strip():
                line, k = (int(x) for x in row.split())
                if (line, k) in where and (line, k) not in chosen:
                    chosen.append((line, k))
    rest = [r for r in sorted(where) if r not in set(chosen)]
    rng.shuffle(rest)
    chosen += rest[:max(0, a.count - len(chosen))]
    rows = ["# Runs of x86-64 forms on a processor; written by tools/sample.py. line, input, form, bytes, fault, before, after."]
    for line, k in sorted(chosen):
        at = 32 + where[(line, k)] * RECORD
        _, fault = struct.unpack_from("<II", data, at)
        name, hexs, _ = forms[line].split("\t")
        rows.append("\t".join([str(line), str(k), name, hexs, str(fault), data[at + 8:at + 8 + STATE].hex(),
                               data[at + 8 + STATE:at + RECORD].hex()]))
    open(a.out, "w", encoding="utf-8", newline="\n").write("\n".join(rows) + "\n")
    print(len(rows) - 1, "runs,", len(groups), "groups")


main()
