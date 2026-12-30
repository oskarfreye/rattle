#!/usr/bin/env python3
"""python3 -I tools/fix_imports.py FILE: replaces the line `from a64.SumStraight use *` by the list of the `st-HEX` names the file uses."""
import re, sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
names = sorted(set(re.findall(r"\bst-[0-9a-f]{8}\b", s)))
s = re.sub(r"^from a64\.SumStraight use .*$", "from a64.SumStraight use " + ", ".join(names), s, flags=re.M)
open(p, "w", encoding="utf-8", newline="\n").write(s)
