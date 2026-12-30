#!/usr/bin/env python3
# Copyright 2026 Rattle Foundation contributors
# SPDX-License-Identifier: Apache-2.0
"""Prints the `Fit` proof term of a block of straight words: python3 -I tools/fit.py WORDS_MODULE NAMEWords FIRST LAST
(indices FIRST to LAST of the list, both included). Used to paste into a proof; the checker, not this script, decides if it is right."""
import re, sys
mod, name, first, last = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
text = open(mod, encoding="utf-8").read()
words = [int(w, 16) for w in re.search(rf"^{name} = \[ (.*) \]$", text, re.M).group(1).split(", ")]
out = "tt"
for i in range(last, first - 1, -1):
    out = f"(mapAt s b {i} _ omega omega hm, st-{words[i]:08x}, {out})"
print(out)
print("[ " + ", ".join(f"{words[i]:#010x}" for i in range(first, last + 1)) + " ]")
