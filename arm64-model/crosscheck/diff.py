#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# Reuses the instruction forms, edge values and operand layout of ../oracle/compare.py (itself
# derived from roscopeco's compare.py, Apache 2.0). This file only adds the second model.
"""Cross-check of our A64 model against DeepMind's Arm64 model (Lean, Apache 2.0).

    diff.py gen   --out CASES [--count N] [--seed S] [--form NAME ...]
    diff.py cmp   CASES OURS THEIRS [--show K]
    diff.py canon CASES OURS THEIRS --out PREFIX
    diff.py list

`gen` writes one line per case: `FORM<TAB>TEXT<TAB>WORD PC DATA SP NZCV X0..X30`. Both
oracles (`DiffOracle.lean`, `dmoracle/DmOracle.lean`) read the last column and print
`WORD STATUS PC NZCV SP X0..X30 BYTES | VIEW`. `cmp` compares pc, NZCV, SP, x0 to x30, the
256 data bytes and the status, and groups the differences by form.
Exit status 0 when everything agrees, 1 when something differs, 2 when the harness fails."""
import argparse, importlib.util, os, random, sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("compare", os.path.join(HERE, "..", "oracle", "compare.py"))
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)
sys.path.insert(0, HERE)
import forms2

PC = 0x400000     # the word is here; compare.py's code slot 256
DATA = 0x10000000  # 256 bytes of data, (i*37+11) mod 256
M64 = 2**64 - 1


def resolve(tok):
    """compare.py writes a register as hex, `D+n` (n bytes into the data) or `C+n` (code slot n)."""
    if tok.startswith("D+"):
        return (DATA + int(tok[2:])) & M64
    if tok.startswith("C+"):
        return (PC + 4 * (int(tok[2:]) - 256)) & M64
    return int(tok, 16)


def pick_sp(rnd):
    return rnd.choice([DATA + 128, DATA + 8, (rnd.getrandbits(64) & ~15) & M64, 0, M64 - 15, 2**63, DATA + 0x100 - 16])


def all_forms():
    f = dict(compare.FORMS)
    f.update(forms2.build(compare))
    return f


def cmd_gen(a):
    forms = all_forms()
    names = a.form or list(forms)
    for n in names:
        if n not in forms:
            sys.exit(f"no form {n}; `diff.py list` shows them")
    lines = []
    for n in names:
        compare.rnd.seed(f"{a.seed}/{n}")
        r2 = random.Random(f"{a.seed}/sp/{n}")
        for _ in range(a.count):
            c = forms[n]()
            x = [resolve(t) for t in c.x[:30]]
            x.append(compare.rnd.choice([compare.value(), PC + 4 * compare.rnd.randrange(-100, 100)]) & M64)
            sp = getattr(c, "sp", None)
            sp = pick_sp(r2) if sp is None else resolve(sp) if isinstance(sp, str) else sp
            fields = [f"{c.word:x}", f"{PC:x}", f"{DATA:x}", f"{sp:x}", f"{c.nzcv:x}"] + [f"{v:x}" for v in x]
            if getattr(c, "v", None) is not None:
                fields += [f"{v:x}" for v in c.v]
            lines.append(f"{c.form}\t{c.text}\t{' '.join(fields)}")
    open(a.out, "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
    print(f"{len(lines)} cases, {len(names)} forms")


def parse(line):
    head, _, view = line.partition(" | ")
    g = head.split()
    if len(g) < 3:
        return None
    return dict(word=g[0], status=g[1], pc=int(g[2], 16), nzcv=int(g[3], 16), sp=int(g[4], 16),
                x=[int(v, 16) for v in g[5:36]], bytes=g[36],
                v=[int(h, 16) for h in g[37:69]], view=view)


def cmd_cmp(a):
    cases = [l.rstrip("\n").split("\t") for l in open(a.cases, encoding="utf-8") if l.strip()]
    ours = open(a.ours, encoding="utf-8").read().splitlines()
    theirs = open(a.theirs, encoding="utf-8").read().splitlines()
    if not (len(cases) == len(ours) == len(theirs)):
        print(f"line counts differ: cases {len(cases)}, ours {len(ours)}, theirs {len(theirs)}", file=sys.stderr)
        return 2
    tally = defaultdict(lambda: [0, 0])
    kinds = defaultdict(list)
    for (form, text, inp), o, t in zip(cases, ours, theirs):
        mo, mt = parse(o), parse(t)
        if mo is None or mt is None:
            print("unreadable output:", o[:80], t[:80], file=sys.stderr)
            return 2
        before = [int(v, 16) for v in inp.split()]
        diffs = []
        if mo["status"] != mt["status"]:
            diffs.append(f"status: ours {mo['status']}, theirs {mt['status']}")
        elif mo["status"] == "ok":
            if mo["pc"] != mt["pc"]:
                diffs.append(f"pc: ours {mo['pc']:#x}, theirs {mt['pc']:#x}")
            if mo["nzcv"] != mt["nzcv"]:
                diffs.append(f"NZCV: ours {mo['nzcv']:04b}, theirs {mt['nzcv']:04b}")
            if mo["sp"] != mt["sp"]:
                diffs.append(f"sp: ours {mo['sp']:#x}, theirs {mt['sp']:#x}")
            for i in range(31):
                if mo["x"][i] != mt["x"][i]:
                    diffs.append(f"x{i}: ours {mo['x'][i]:#x}, theirs {mt['x'][i]:#x}")
            for i in range(32):
                if mo["v"][i] != mt["v"][i]:
                    diffs.append(f"v{i}: ours {mo['v'][i]:#x}, theirs {mt['v'][i]:#x}")
            if mo["bytes"] != mt["bytes"]:
                k = next(i for i in range(256) if mo["bytes"][2 * i:2 * i + 2] != mt["bytes"][2 * i:2 * i + 2])
                diffs.append(f"data[{k}]: ours {mo['bytes'][2 * k:2 * k + 2]}, theirs {mt['bytes'][2 * k:2 * k + 2]}")
        tally[form][1 if diffs else 0] += 1
        if diffs:
            key = (form, diffs[0].split(":")[0] + ("/" + mo["status"] + "-" + mt["status"] if diffs[0].startswith("status") else ""))
            if len(kinds[key]) < a.show:
                kinds[key].append((text, before, mo, mt, diffs))
    bad = sum(v[1] for v in tally.values())
    for (form, kind), ex in kinds.items():
        n = sum(1 for _ in ex)
        for text, before, mo, mt, diffs in ex:
            print(f"DIFFERENCE in {form} ({kind}): {text}   word {before[0]:08x}")
            print(f"   before: nzcv {before[4]:04b} sp {before[3]:#x} " + " ".join(f"x{i}={v:#x}" for i, v in enumerate(before[5:]) if v and i < 4))
            print(f"   ours : {mo['status']} {mo['view']}")
            print(f"   theirs: {mt['status']}")
            print("   differs in: " + "; ".join(diffs[:5]))
    total = sum(sum(v) for v in tally.values())
    print(f"{total - bad} of {total} cases agree")
    for n, (ok, no) in tally.items():
        print(f"  {n:12} {ok:6} agree" + (f", {no} differ" if no else ""))
    return 1 if bad else 0


def cmd_canon(a):
    """Logical immediates whose `immr` has bits above the element size: Arm's DecodeBitMasks ignores
    them (R = UInt(immr AND levels)) and their decoder refuses the word. Make the same word with
    `immr` cut to the element size, so that their model can run it, and compare with our result of the
    original word. Writes CASES2, OURS2 (our lines of those cases) and the input for their model."""
    cases = [l.rstrip("\n").split("\t") for l in open(a.cases, encoding="utf-8") if l.strip()]
    ours = open(a.ours, encoding="utf-8").read().splitlines()
    theirs = open(a.theirs, encoding="utf-8").read().splitlines()
    c2, o2, i2 = [], [], []
    for (form, text, inp), o, t in zip(cases, ours, theirs):
        mo, mt = parse(o), parse(t)
        if mt["status"] != "undecoded" or mo["status"] != "ok" or not any(k in mo["view"] for k in ("andImm", "orrImm", "eorImm", "andsImm")):
            continue
        f = inp.split()
        w = int(f[0], 16)
        n, immr, imms = w >> 22 & 1, w >> 16 & 63, w >> 10 & 63
        levels = 63 if n else next((l for l, b in ((31, 5), (15, 4), (7, 3), (3, 2), (1, 1)) if not imms >> b & 1), 0)
        w2 = w & ~(63 << 16) | (immr & levels) << 16
        f[0] = f"{w2:x}"
        c2.append(f"{form}\t{text} [immr {immr} cut to {immr & levels}]\t{' '.join(f)}")
        o2.append(o)
        i2.append(" ".join(f))
    open(a.out + ".cases.tsv", "w", encoding="utf-8", newline="\n").write("\n".join(c2) + ("\n" if c2 else ""))
    open(a.out + ".ours.txt", "w", encoding="utf-8", newline="\n").write("\n".join(o2) + ("\n" if o2 else ""))
    open(a.out + ".in.txt", "w", encoding="utf-8", newline="\n").write("\n".join(i2) + ("\n" if i2 else ""))
    print(f"{len(c2)} logical immediates with an immr above the element size")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gen")
    g.add_argument("--out", required=True)
    g.add_argument("--count", type=int, default=200)
    g.add_argument("--seed", type=int, default=1)
    g.add_argument("--form", nargs="*")
    c = sub.add_parser("cmp")
    c.add_argument("cases"); c.add_argument("ours"); c.add_argument("theirs")
    c.add_argument("--show", type=int, default=2)
    k = sub.add_parser("canon")
    k.add_argument("cases"); k.add_argument("ours"); k.add_argument("theirs"); k.add_argument("--out", required=True)
    sub.add_parser("list")
    a = ap.parse_args()
    if a.cmd == "list":
        print("\n".join(all_forms()))
        return 0
    if a.cmd == "canon":
        return cmd_canon(a) or 0
    return cmd_gen(a) or 0 if a.cmd == "gen" else cmd_cmp(a)


if __name__ == "__main__":
    sys.exit(main())
