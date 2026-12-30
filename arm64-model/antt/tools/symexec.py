#!/usr/bin/env python3
# Copyright 2026 Rattle Foundation contributors
# SPDX-License-Identifier: Apache-2.0
"""Runs the words of one function symbolically and prints an AnTT module with what a person would otherwise write by hand: for every path through the
function (both ways of each conditional branch, unless told otherwise) the states, the proof that `runN` reaches the last state, the value of every
register and of the stack pointer there, the frame fact "every other register is as before", and "memory is unchanged outside the stack window".
Nothing here is trusted: the module is checked by `antt`, and a wrong guess of this script makes a lemma that `antt` refuses.

    python3 -I tools/symexec.py WORDS.antt NAMEWords STRAIGHT_MODULE FUNCTION OUT.antt [--entry I] [--last I] [--assume I:taken|not]...

WORDS.antt is a module from `extract_program.py`, STRAIGHT_MODULE the module that `gen_straight.py` wrote for it, FUNCTION the name that prefixes what is printed.
The function is the words ENTRY to LAST (default: all). What it understands: the 23 forms of the model that `Exec.antt` has, calls (`bl`) and loops are not
yet (a path that meets one is reported and skipped), and memory only through the stack: a word that stores or loads must address it from sp or from a
register that holds an address derived from sp. Conditional branches after a compare are understood for the codes cs, cc, ge and lt."""
import os
import re
import sys

M = 1 << 64


# ---------------------------------------------------------------- decoding
def sx(v, bits):
    return v - (1 << bits) if v >> (bits - 1) else v


def decode(w):
    rd, rn, rm = w & 31, (w >> 5) & 31, (w >> 16) & 31
    if w >> 23 == 0x1A5:
        return ("movz", rd, (w >> 5) & 0xFFFF, (w >> 21) & 3)
    if w >> 23 == 0x1E5:
        return ("movk", rd, (w >> 5) & 0xFFFF, (w >> 21) & 3)
    if (w >> 24) & 0x1F == 0x11 and w >> 31 == 1:
        imm = ((w >> 10) & 0xFFF) << (12 if (w >> 22) & 1 else 0)
        return ("addsub_i", (w >> 30) & 1, (w >> 29) & 1, rd, rn, imm)
    if (w >> 24) & 0x1F == 0x0B and (w >> 21) & 1 == 0 and w >> 31 == 1 and (w >> 22) & 3 == 0:
        return ("addsub_r", (w >> 30) & 1, (w >> 29) & 1, rd, rn, rm, (w >> 10) & 63)
    if (w >> 24) & 0x1F == 0x0A and (w >> 21) & 1 == 0 and w >> 31 == 1 and (w >> 22) & 3 == 0:
        return ("logic_r", (w >> 29) & 3, rd, rn, rm, (w >> 10) & 63)
    if w >> 26 == 5:
        return ("b", sx(w & 0x3FFFFFF, 26))
    if w >> 26 == 0x25:
        return ("bl", sx(w & 0x3FFFFFF, 26))
    if w & 0xFF000010 == 0x54000000:
        return ("bcond", w & 15, sx((w >> 5) & 0x7FFFF, 19))
    if (w & 0xFFFFFC1F) == 0xD65F0000:
        return ("ret", rn)
    if (w >> 27) & 7 == 5 and w >> 30 == 2 and (w >> 26) & 1 == 0 and (w >> 23) & 7 in (1, 2, 3):
        idx = {1: 1, 3: 0, 2: 2}[(w >> 23) & 7]
        return ("ldp" if (w >> 22) & 1 else "stp", rd, (w >> 10) & 31, rn, idx, (w >> 15) & 0x7F)
    return ("unknown",)


# ---------------------------------------------------------------- symbolic values
class V:
    """A register value: `simp` for statements, `raw` as the model computes it (for lemma arguments and hints), `off` if it is sp0 + off."""
    def __init__(self, simp, raw, off=None):
        self.simp, self.raw, self.off = simp, raw, off


def par(e):
    return e if re.fullmatch(r"[\w.]+|\(.*\)", e) and not " " in e.strip("()") or e.isdigit() or e.startswith("(") and e.endswith(")") and balanced(e) else f"({e})"


def balanced(e):
    d = 0
    for i, c in enumerate(e):
        d += (c == "(") - (c == ")")
        if d == 0 and i < len(e) - 1:
            return False
    return d == 0


def P(e):
    return e if e.isdigit() or re.fullmatch(r"[\w.]+", e) or (e.startswith("(") and balanced(e)) else f"({e})"


def sp_expr(off):
    return "s.sp" if off == 0 else (f"wsub s.sp {-off}" if off < 0 else f"wadd s.sp {off}")


def spv(off):
    return V(sp_expr(off), sp_expr(off), off)


class Sym:
    def __init__(self):
        self.regs, self.spoff, self.flags, self.mem, self.slots, self.cur = {}, 0, None, [], [], 1

    def copy(self):
        o = Sym()
        o.regs, o.spoff, o.flags, o.mem = dict(self.regs), self.spoff, self.flags, list(self.mem)
        o.slots = getattr(self, 'slots', [])
        o.cur = self.cur
        return o

    def reg(self, k):
        if k == 31:
            return V("0", "0")
        return self.regs.get(k, V(f"s.regs {k}", f"s.regs {k}"))

    def src(self, k):  # readRegSP
        if k == 31:
            return V(sp_expr(self.spoff), f"(@{self.cur - 1}@).sp", self.spoff)
        return self.reg(k)


def wop(name, a, b, sgn=0):
    """wadd / wsub of two values; constants folded, sp offsets kept."""
    if a.simp.isdigit() and b.simp.isdigit():
        n = (int(a.simp) + (-1 if name == "wsub" else 1) * int(b.simp)) % M
        return V(str(n), str(n))
    off = None
    if a.off is not None and b.simp.isdigit():
        off = a.off + (-1 if name == "wsub" else 1) * int(b.simp)
        if abs(off) < M // 2 and name:
            return V(sp_expr(off), f"{name} {P(a.raw)} {P(b.raw)}", off)
    return V(f"{name} {P(a.simp)} {P(b.simp)}", f"{name} {P(a.raw)} {P(b.raw)}")


def shl_(v, amt):
    if amt == 0:
        return V(v.simp, f"shl {P(v.raw)} 0")
    return V(f"shl {P(v.simp)} {amt}", f"shl {P(v.raw)} {amt}")


# ---------------------------------------------------------------- paths
class Step:
    pass


CHUNK = 100


def run_path(words, entry, last, assume, stops, inv_regs=None, inv_slots=None):
    """Yields (steps, final Sym, notes); a step is a dict describing one word and the symbolic effect."""
    out = []

    def go(idx, sym, steps, dirs):
        while True:
            if idx in stops and steps:
                out.append((None, steps, sym))
                return
            if idx > last or idx < entry:
                out.append(("leaves the function at word %d" % idx, steps))
                return
            w = words[idx]
            d = decode(w)
            st = {"idx": idx, "w": w, "d": d, "before": sym}
            sym = sym.copy()
            sym.cur = len(steps) + 1
            kind = d[0]
            if kind == "unknown":
                out.append((f"word {idx} ({w:#010x}) is not understood ({kind})", steps))
                return
            if kind == "bl":
                jstep = len(steps) + 1
                ra = V(f"wadd (@{jstep - 1}@).pc 4", f"wadd (@{jstep - 1}@).pc 4")
                ra.ret = idx + 1
                sym.regs[30] = ra
                st["target"] = idx + d[1]
                st["steps_kind"] = "call"
                st["after"] = sym
                steps = steps + [st]
                idx = idx + d[1]
                continue
            if kind == "movz":
                sym.regs[d[1]] = V(str((d[2] << (16 * d[3])) % M), str((d[2] << (16 * d[3])) % M)) if d[1] != 31 else None
            elif kind == "movk":
                old = sym.reg(d[1])
                if not old.simp.isdigit():
                    out.append((f"word {idx}: movk of a symbolic value", steps))
                    return
                n = (int(old.simp) & ~(0xFFFF << (16 * d[3])) | (d[2] << (16 * d[3]))) % M
                sym.regs[d[1]] = V(str(n), str(n))
            elif kind == "addsub_i":
                _, op, S, rd, rn, imm = d
                a = sym.src(rn)
                v = wop("wsub" if op else "wadd", a, V(str(imm), str(imm)))
                if S:
                    y = V(str(imm), str(imm))
                    sym.flags = (a.raw, y.raw, op, idx, a.simp, y.simp)
                    if rd != 31:
                        sym.regs[rd] = v
                else:
                    if rd == 31:
                        if v.off is None:
                            out.append((f"word {idx}: sp is set from a value that is not sp-relative", steps))
                            return
                        sym.spoff = v.off
                    else:
                        sym.regs[rd] = v
            elif kind == "addsub_r":
                _, op, S, rd, rn, rm, amt = d
                a, bb = sym.reg(rn), sym.reg(rm)
                y = shl_(bb, amt)
                v = wop("wsub" if op else "wadd", a, V(y.simp, y.raw))
                if S:
                    sym.flags = (a.raw, y.raw, op, idx, a.simp, y.simp)
                if rd != 31 and not (S and rd == 31):
                    sym.regs[rd] = v
            elif kind == "logic_r":
                _, opc, rd, rn, rm, amt = d
                a, bb = sym.reg(rn), sym.reg(rm)
                if opc == 1 and rn == 31 and amt == 0:  # mov rd, rm
                    if rd != 31:
                        sym.regs[rd] = V(bb.simp, f"bit_or 0 ({P(bb.raw)} * 1 % {M})", bb.off)
                        sym.regs[rd].mov = bb.raw
                else:
                    out.append((f"word {idx}: this logical form is not understood", steps))
                    return
            elif kind in ("stp", "ldp"):
                _, rt, rt2, rn, idx_t, imm = d
                off = sx(imm, 7) * 8
                base = sym.src(rn)
                if base.off is None:
                    out.append((f"word {idx}: address is not derived from sp", steps))
                    return
                addr = base.off + (0 if idx_t == 1 else off)
                st["addr"] = addr
                jstep = len(steps) + 1
                if kind == "stp":
                    v1, v2 = sym.reg(rt), sym.reg(rt2)
                    st["vals"] = (v1, v2)
                    sym.mem.append((addr, v1, jstep, 1))
                    sym.mem.append((addr + 8, v2, jstep, 2))
                else:
                    st["loads"] = []
                    for rr, a in ((rt, addr), (rt2, addr + 8)):
                        hit = None
                        for (ma, mv, mj, mslot) in reversed(sym.mem):
                            if ma == a:
                                hit = (ma, mv, mj, mslot)
                                break
                            if abs(ma - a) < 8:
                                out.append((f"word {idx}: a load overlaps a store only partly", steps))
                                return
                        if hit is None:
                            out.append((f"word {idx}: a load from memory that this path did not store", steps))
                            return
                        st["loads"].append((rr, a, hit))
                        if rr != 31:
                            sym.regs[rr] = V(hit[1].simp, hit[1].raw, hit[1].off)
                            sym.regs[rr].load = (jstep, rr)
                            if getattr(hit[1], "ret", None) is not None:
                                sym.regs[rr].ret = hit[1].ret
                if idx_t != 2:
                    if rn == 31:
                        sym.spoff = base.off + off
                    else:
                        sym.regs[rn] = V(sp_expr(base.off + off), wop("wadd", base, V(str(off % M), str(off % M))).raw, base.off + off)
            elif kind == "b":
                target = idx + d[1]
                st["target"] = target
                st["steps_kind"] = "jump"
                steps = steps + [st]
                st["after"] = sym
                idx = target
                continue
            elif kind == "bcond":
                code = d[1]
                if sym.flags is None:
                    out.append((f"word {idx}: branch without a compare before it", steps))
                    return
                a, y, op, cidx, asimp, ysimp = sym.flags
                if not op or code not in (2, 3, 10, 11):
                    out.append((f"word {idx}: condition {code} after this compare is not understood", steps))
                    return
                target = idx + d[2]
                for taken in (True, False):
                    key = idx
                    if key in assume and assume[key] != taken:
                        continue
                    s2 = sym.copy()
                    st2 = dict(st)
                    st2.update({"taken": taken, "target": target, "cond": (code, a, y, asimp, ysimp), "steps_kind": "cond", "after": s2})
                    go(target if taken else idx + 1, s2, steps + [st2], dirs + [taken])
                return
            elif kind == "ret":
                v30 = sym.reg(d[1])
                st["after"] = sym
                if getattr(v30, "ret", None) is not None:
                    st["steps_kind"] = "retcall"
                    st["target"] = v30.ret
                    steps = steps + [st]
                    idx = v30.ret
                    continue
                st["steps_kind"] = "ret"
                steps = steps + [st]
                out.append((None, steps, sym))
                return
            st["after"] = sym
            st["steps_kind"] = "straight"
            steps = steps + [st]
            idx += 1

    init = Sym()
    for k, off in (inv_regs or {}).items():
        init.regs[k] = spv(off)
    for n_, (off, val) in enumerate(inv_slots or []):
        v = V(val.lstrip("?"), val.lstrip("?"))
        init.mem.append((off, v, 0, 1))
        init.slots = getattr(init, "slots", []) + [(n_, off, val)]
    go(entry, init, [], [])
    return out


# ---------------------------------------------------------------- printing
COND = {  # code -> (lemma when taken, hypothesis when taken, lemma when not taken, hypothesis when not taken, range)
    2: ("condCS-true", "{y} ≤ {a}", "condCS-false", "{a} < {y}", 64),
    3: ("condCC-true", "{a} < {y}", "condCC-false", "{y} ≤ {a}", 64),
    10: ("condGE-true", "{y} ≤ {a}", "condGE-false", "{a} < {y}", 63),
    11: ("condLT-true", "{a} < {y}", "condLT-false", "{y} ≤ {a}", 63),
}


def reads_regs(text):
    return sorted({int(m) for m in re.findall(r"s\.regs (\d+)", text)})


def main(argv):
    pos = [a for a in argv if not a.startswith("--")]
    mod, name, straight, fn, out = pos[:5]
    opts = {}
    assume = {}
    stops = set()
    inv_regs, inv_slots = {}, []
    i = 0
    while i < len(argv):
        if argv[i] in ("--entry", "--last"):
            opts[argv[i]] = int(argv[i + 1])
            i += 1
        elif argv[i] == "--reg":
            k, v = argv[i + 1].split("=")
            inv_regs[int(k)] = int(v.replace("sp", "").replace("+", "") or 0)
            i += 1
        elif argv[i] == "--slot":
            k, v = argv[i + 1].split("=")
            inv_slots.append((int(k), v))
            i += 1
        elif argv[i] == "--stop":
            stops.add(int(argv[i + 1]))
            i += 1
        elif argv[i] == "--assume":
            k, v = argv[i + 1].split(":")
            assume[int(k)] = v == "taken"
            i += 1
        i += 1
    text = open(mod, encoding="utf-8").read()
    words = [int(w, 16) for w in re.search(rf"^{name} = \[ (.*) \]$", text, re.M).group(1).split(", ")]
    entry, last = opts.get("--entry", 0), opts.get("--last", len(words) - 1)
    modname = re.sub(r"\.antt$", "", os.path.basename(mod))
    N = len(words)
    lines = [
        "-- Copyright 2026 Rattle Foundation contributors", "-- SPDX-License-Identifier: Apache-2.0", "",
        f"-- Generated by tools/symexec.py from {modname}.antt: do not edit by hand. Nothing here is trusted: `antt check` checks every line.",
        f"-- The function `{fn}`: words {entry} to {last} of {name}, run symbolically along each path.",
        "from Prim.Native.Nat use ℕ, ◌+◌, ◌-◌, ◌*◌, ◌/◌, ◌%◌, ◌^◌, ◌<◌, ◌≤◌, bit_or",
        "from native.Bool use eqb, eqb-eq-false_iff, eqb-eq-true_iff",
        "from native.Bits use zero-bit_or",
        "from std.Bool use Bool, false, true",
        "from std.List use List, [], ◌∷◌",
        "from std.Logic use inl, inr, ◌⊎◌, ◌≢◌",
        "from std.Option use Option, none, some",
        "from std.Path use refl, ◌≡◌, ap, sym, ◌∙◌",
        "from a64.Word use Word, msb, shl, wadd, wnot, wrap, wsub",
        "from a64.State use State, readMem, writeMem, nextPc",
        "from a64.Block use BlockRes, Fit, Straight, exe, exes, runBlock",
        "from a64.Exec use pairOffset",
        "from a64.Cond use condCC-false, condCC-true, condCS-false, condCS-true, condGE-false, condGE-true, condLT-false, condLT-true",
        "from a64.Decode use decode",
        "from a64.MemLemmas use mem-other, readMem-apart, readMem-below, readMem-mem, readMem-same",
        "from a64.Proof use runN, stepAt",
        "from a64.Replay use nth",
        "from a64.Seq use runSeq",
        "from a64.Step use aligned-ok, step, stepDecoded",
        f"from a64.{modname} use {name}",
        f"from a64.{straight} use " + ", ".join(f"st-{w:08x}" for w in sorted({w for w in words[entry:last + 1] if decode(w)[0] not in ('b', 'bl', 'bcond', 'ret', 'unknown')})),
        "",
        f"-- The code map holds the {N} words at b, b + 4, ...",
        f"abbrev pub {fn}Mapped : ℕ → State → Type 0",
        f"{fn}Mapped b s = (i : ℕ) → i < {N} → s.code (b + 4 * i) ≡ some (nth {name} i)",
        "",
        f"pub {fn}MapAt : (s : State) (b k q : ℕ) → q ≡ b + 4 * k → k < {N} → {fn}Mapped b s → s.code q ≡ some (nth {name} k)",
        f"{fn}MapAt s b k q hq hk hm = rw hq (hm k hk)",
        "",
    ]
    paths = run_path(words, entry, last, assume, stops, inv_regs, inv_slots)
    npath = 0
    for res in paths:
        if res[0] is not None:
            lines += [f"-- path skipped: {res[0]}", ""]
            continue
        _, steps, final = res
        pre = f"{fn}{npath}"
        npath += 1
        lines += gen_path(pre, fn, name, N, words, steps, final)
    text_out = "\n".join(lines).rstrip("\n") + "\n"
    if "--check" in argv:
        same = open(out, encoding="utf-8").read() == text_out
        print(("ok: " if same else "DIFFERS: ") + out)
        return 0 if same else 1
    open(out, "w", encoding="utf-8", newline="\n").write(text_out)
    print(f"{npath} path(s), {len(lines)} lines")
    return 0


def gen_path(pre, fn, name, N, words, steps, final):
    L = []
    n = len(steps)

    def S(j):
        return "s" if j == 0 else f"({pre}S{j} s)"

    def pcof(j):
        return 4 * steps[j]["idx"]

    # ---- hypotheses
    conds = []
    movs = []
    all_text = ""
    for j, st in enumerate(steps):
        if st["steps_kind"] == "cond":
            code, a, y, asimp, ysimp = st["cond"]
            tl, th, fl, fh, rng = COND[code]
            hyp = (th if st["taken"] else fh).format(a=P(asimp), y=P(ysimp))
            conds.append((f"c{j + 1}", hyp, rng, asimp, ysimp, j + 1))
            all_text += asimp + " " + ysimp + " "
    for sym in [st["after"] for st in steps]:
        for v in sym.regs.values():
            if v is not None:
                all_text += v.raw + " "
                if getattr(v, "mov", None):
                    movs.append(f"zero-bit_or ({P(v.mov)} * 1 % {M})")
    stores_text = ""
    minoff = 0
    for st in steps:
        d = st["d"]
        if "addr" in st:
            minoff = min(minoff, st["addr"])
            for k in (0, 1):
                if "vals" in st:
                    all_text += st["vals"][k].raw + " "
        minoff = min(minoff, st["after"].spoff)
    movs = list(dict.fromkeys(movs))
    reg_reads = reads_regs(all_text)
    slots = steps[0]["before"].slots
    params = [v.lstrip("?") for _, _, v in slots if v.startswith("?")]
    PS = "".join(" " + q for q in params)
    PB = f" ({' '.join(params)} : ℕ)" if params else ""
    fields = [("hsp", f"s.sp < 9223372036854775808"), ("hlow", f"{-minoff} ≤ s.sp"), ("halign", "s.sp % 16 ≡ 0")]
    for q in params:
        fields.append((f"w{q}", f"{q} < {M}"))
    for k0, v0 in sorted(steps[0]["before"].regs.items()):
        fields.append((f"r{k0}", f"s.regs {k0} ≡ {sp_expr(v0.off)}"))
    for n_, off, v in slots:
        fields.append((f"m{n_}", f"readMem s ({sp_expr(off)}) ≡ {v.lstrip('?')}"))
    fields += [(f"w{k}", f"s.regs {k} < {M}") for k in reg_reads]
    for c, hyp, rng, a, y, j in conds:
        fields.append((c, hyp))
        if rng == 63:
            fields.append((c + "a", f"{P(a)} < 9223372036854775808"))
            fields.append((c + "y", f"{P(y)} < 9223372036854775808"))
    L.append(f"-- Path {pre}: " + ", ".join(f"{h}" for _, h in fields[3:]) if len(fields) > 3 else f"-- Path {pre}")
    L.append(f"pub record {pre}Hyp (s : State){PB} : Type 0 where")
    for fnm, ty in fields:
        L.append(f"  pub {fnm} : {ty}")
    L.append("")
    hint_list = [f"h.{f}" for f, _ in fields] + movs
    H = "(" + ", ".join(hint_list) + ")"

    FL, reg_fact_fn, final_fn, reg_fact_sp = make_facts(pre, steps, final, n, S, H, hint_list, movs, PS, PB)
    # ---- states
    for j, st in enumerate(steps, 1):
        k = st["steps_kind"]
        if k == "straight":
            body = f"exe {st['w']:#010x} {S(j - 1)}"
        elif k in ("jump", "cond"):
            off = ((4 * (st["target"] - st["idx"]) if (k == "jump" or st["taken"]) else 4)) % M
            body = f"record {S(j - 1)} {{ pc = wadd {S(j - 1)}.pc {off} }}"
        else:
            body = f"exe {st['w']:#010x} {S(j - 1)}"
        kw = "pub" if j == n else "abbrev pub"
        L += [f"{kw} {pre}S{j} : State → State", f"{pre}S{j} s = {body}", ""]

    Lhead, L = L, []

    def sp_ok(j):
        """Evidence that word j (1-based) does not fault: a load or store through SP needs the SP before it to be a multiple of 16."""
        d = steps[j - 1]["d"]
        if d[0] not in ("ldp", "stp") or d[3] != 31:
            return "refl"
        if j == 1:
            return "aligned-ok s h.halign"
        return f"aligned-ok {S(j - 1)} (omega (h.halign, {reg_fact_sp(j - 1)} s{PS} h))"

    # ---- run
    segs = []  # (kind, first step j, last step j)
    j = 1
    while j <= n:
        if steps[j - 1]["steps_kind"] == "straight":
            e = j
            while e + 1 <= n and steps[e]["steps_kind"] == "straight" and e + 1 - j < CHUNK:  # a block of more than CHUNK words is cut: antt takes time quadratic in a block
                e += 1
            segs.append(("block", j, e))
            j = e + 1
        else:
            segs.append(("step", j, j))
            j += 1
    first_pc = 4 * steps[0]["idx"]
    ends_ret = steps[-1]["steps_kind"] == "ret"
    end_idx = steps[-1]["idx"] + 1 if steps[-1]["steps_kind"] == "straight" else (steps[-1]["target"] if steps[-1]["steps_kind"] in ("jump", "call", "retcall") or steps[-1].get("taken") else steps[-1]["idx"] + 1)
    runty = f"runN {n} s ≡ some ({pre}S{n} s)" if ends_ret else f"(runN {n} s ≡ some ({pre}S{n} s)) × ({S(n)}.pc ≡ b + {4 * end_idx}) × ({S(n)}.code ≡ s.code)"
    L.append(f"pub {pre}Run : (b : ℕ) (s : State){PB} → s.pc ≡ b + {first_pc} → {fn}Mapped b s → b + {4 * N} < {M} → {pre}Hyp s{PS} → {runty}")
    L.append(f"unfolding decode {pre}S{n}")
    L.append(f"{pre}Run b s{PS} hp hm hb h = RUNCHAIN")
    L.append("  where")
    L.append(f"    pc0 : s.pc ≡ b + {first_pc}")
    L.append("    pc0 = hp")
    L.append("    code0 : s.code ≡ s.code")
    L.append("    code0 = refl")
    chain = None
    covered = 0
    for si, (kind, a, e) in enumerate(segs):
        pa = 4 * steps[a - 1]["idx"]
        if kind == "block":
            ws = [steps[x - 1]["w"] for x in range(a, e + 1)]
            wl = "[ " + ", ".join(f"{w:#010x}" for w in ws) + " ]"
            fit = "tt"
            al = "tt"
            for x in range(e, a - 1, -1):
                al = f"({sp_ok(x)}, {al})"
            for x in range(e, a - 1, -1):
                idxw = steps[x - 1]["idx"]
                fit = f"({fn}MapAt s b {idxw} _ omega omega hm, st-{steps[x - 1]['w']:08x}, {fit})"
            L.append(f"    r{si} : BlockRes {wl} (b + {pa}) {S(a - 1)} s.code")
            L.append(f"    r{si} = runBlock {wl} (b + {pa}) {S(a - 1)} s.code pc{a - 1} code{a - 1} {fit} {al} omega")
            pend = 4 * steps[e - 1]["idx"] + 4
            L.append(f"    pc{e} : {S(e)}.pc ≡ b + {pend}")
            L.append(f"    pc{e} = r{si}.1 ∙ omega")
            L.append(f"    code{e} : {S(e)}.code ≡ s.code")
            L.append(f"    code{e} = r{si}.2")
            runp = f"r{si}.0"
            cnt = e - a + 1
        else:
            st = steps[a - 1]
            idxw = st["idx"]
            mp = f"{fn}MapAt s b {idxw} _ omega omega hm"
            k = st["steps_kind"]
            L.append(f"    e{a} : step {S(a - 1)} ≡ some {S(a)}")
            fetch = f"stepAt {S(a - 1)} (b + {pa}) {st['w']:#010x} pc{a - 1} (ap (λ f. f (b + {pa})) code{a - 1} ∙ {mp}) ({sp_ok(a)})"
            if k == "cond":
                code, ca, cy, _, _ = st["cond"]
                tl, th, fl, fh, rng = COND[code]
                lem = tl if st["taken"] else fl
                toks = sorted({int(t) for t in re.findall(r"@(\d+)@", ca + " " + cy) if int(t) > 0})
                extra = [f"{reg_fact_sp(t)} s{PS} h" for t in toks]
                HC = "(" + ", ".join(hint_list + extra) + ")"
                ar = f"(omega {HC}) (omega {HC}) (omega {HC})"
                L.append(f"    e{a} = {fetch} ∙ rw ({lem} {P(ca)} {P(cy)} {ar}) refl")
            else:
                L.append(f"    e{a} = {fetch} ∙ refl")
            L.append(f"    r{si} : runN 1 {S(a - 1)} ≡ some {S(a)}")
            L.append(f"    r{si} = rw e{a} refl")
            if k in ("call", "retcall"):
                tgt = 4 * st["target"]
                L.append(f"    pc{a} : {S(a)}.pc ≡ b + {tgt}")
                if k == "call":
                    L.append(f"    pc{a} = omega pc{a - 1}")
                else:
                    f30 = reg_fact_fn(a - 1, 30)
                    ra = re.search(r"@(\d+)@", steps[a - 2]["after"].reg(30).simp).group(1)
                    L.append(f"    pc{a} = omega ({f30} s{PS} h, pc{ra})")
                L.append(f"    code{a} : {S(a)}.code ≡ s.code")
                L.append(f"    code{a} = code{a - 1}")
            elif k != "ret":
                tgt = 4 * (st["target"] if (k == "jump" or st["taken"]) else st["idx"] + 1)
                off = (tgt - pa) % M
                L.append(f"    pc{a} : {S(a)}.pc ≡ b + {tgt}")
                L.append(f"    pc{a} = ap (λ x. wadd x {off}) pc{a - 1} ∙ omega")
                L.append(f"    code{a} : {S(a)}.code ≡ s.code")
                L.append(f"    code{a} = code{a - 1}")
            runp = f"r{si}"
            cnt = 1
        if chain is None:
            chain = runp
        else:
            chain = f"runSeq {covered} {cnt} s {S(a - 1)} {S(e)} ({chain}) {runp}"
        covered += cnt
    L = [l.replace("RUNCHAIN", chain if ends_ret else f"({chain}, pc{n}, code{n})") for l in L]
    L.append("")
    cut = len(FL)
    final_fn()
    out_lines = Lhead + FL[:cut] + L + FL[cut:]
    return [re.sub(r"@(\d+)@", lambda m: S(int(m.group(1))), l) for l in out_lines]


def make_facts(pre, steps, final, n, S, H, hint_list, movs, PS, PB):
    L = []
    sig = f"(s : State){PB} → {pre}Hyp s{PS} →"
    unf = f"unfolding decode {pre}S{n}"
    made = {}

    def after(j):
        return None if j == 0 else steps[j - 1]["after"]

    def sp_fact(j):
        if j == 0:
            return None
        name = f"{pre}Sp{j}"
        if name not in made:
            made[name] = True
            L.extend([f"pub {name} : {sig} {S(j)}.sp ≡ {sp_expr(after(j).spoff)}", unf, f"{name} s{PS} h = omega {H}", ""])
        return name

    def reg_fact(j, i):
        if j == 0:
            return None
        v = after(j).reg(i)
        if getattr(v, "load", None):
            return ld_chain(v.load[0], i)
        name = f"{pre}Rg{j}x{i}"
        if name not in made:
            made[name] = True
            L.extend([f"pub {name} : {sig} {S(j)}.regs {i} ≡ {v.simp}", unf, f"{name} s{PS} h = omega {H}", ""])
        return name

    def base_fact(j, rn):
        return sp_fact(j) if rn == 31 else reg_fact(j, rn)

    def addr_model(st, j):
        X = S(j - 1)
        _, rt, rt2, rn, idx_t, imm = st["d"]
        base = f"{X}.sp" if rn == 31 else f"{X}.regs {rn}"
        a1 = base if idx_t == 1 else f"wadd {P(base)} (pairOffset {imm})"
        return a1, f"wadd ({a1}) 8"

    def val(j, rt):
        return "0" if rt == 31 else f"{S(j - 1)}.regs {rt}"

    def ld_chain(k, rr, slot_addr=None):
        name = f"{pre}Ld{k}x{rr}" if slot_addr is None else f"{pre}Slot{'m' if slot_addr < 0 else ''}{abs(slot_addr)}"
        if name in made:
            return name
        made[name] = True
        if slot_addr is None:
            st = steps[k - 1]
            hit = [x for x in st["loads"] if x[0] == rr][-1]
            _, a, (ma, mv, js, slot) = hit
            slot_ld = 1 if a == st["addr"] else 2
            Alk = addr_model(st, k)[slot_ld - 1]
        else:
            ma, mv, js, slot = [m for m in final.mem if m[0] == slot_addr][-1]
            st = {"d": (None, None, None, 31)}
            Alk = f"wadd {S(n)}.sp {(slot_addr - final.spoff) % M}"
        init = js == 0
        if init:
            AM = P(sp_expr(ma))
            Xs = S(k - 1)
            facts = [f for f in [(sp_fact(n) if slot_addr is not None else base_fact(k - 1, st["d"][3]))] if f]
            sst = None
        else:
            sst = steps[js - 1]
            A1, A2 = addr_model(sst, js)
            AM = P(A1) if slot == 1 else P(A2)
            Xs, X2 = S(k - 1), S(js - 1)
            facts = [f for f in [(sp_fact(n) if slot_addr is not None else base_fact(k - 1, st["d"][3])), base_fact(js - 1, sst["d"][3])] if f]
        for j in range(js + 1, k):
            if steps[j - 1]["d"][0] == "stp":
                f = base_fact(j - 1, steps[j - 1]["d"][3])
                if f:
                    facts.append(f)
        rt_s = None if init else (sst["d"][1] if slot == 1 else sst["d"][2])
        vfact = reg_fact(js - 1, rt_s) if (rt_s is not None and rt_s != 31) else None
        if vfact:
            facts.append(vfact)
        facts = list(dict.fromkeys(facts))
        HX = "(" + ", ".join(hint_list + [f"{f} s{PS} h" for f in facts]) + ")"
        ls = []  # (type, proof)
        if slot_addr is None:
            ls.append((f"{S(k)}.regs {rr} ≡ readMem {Xs} {P(Alk)}", "refl"))
            ls.append((f"readMem {Xs} {P(Alk)} ≡ readMem {Xs} {AM}", f"ap (readMem {Xs}) (omega {HX})"))
        else:
            ls.append((f"readMem {Xs} {P(Alk)} ≡ readMem {Xs} {AM}", f"ap (readMem {Xs}) (omega {HX})"))
        LHS = f"{S(k)}.regs {rr}" if slot_addr is None else f"readMem {Xs} {P(Alk)}"
        cur = k - 1
        for j in range(k - 1, js, -1):
            stj = steps[j - 1]
            if stj["d"][0] != "stp":
                continue
            if cur != j:
                ls.append((f"readMem {S(cur)} {AM} ≡ readMem {S(j)} {AM}", f"readMem-mem {S(cur)} {S(j)} {AM} refl"))
            Xj = S(j - 1)
            B1, B2 = addr_model(stj, j)
            V1, V2 = val(j, stj["d"][1]), val(j, stj["d"][2])
            W1 = f"writeMem (nextPc {Xj}) ({B1}) ({V1})"
            W2 = f"writeMem ({W1}) ({B2}) ({V2})"
            amoff = ma
            ls.append((f"readMem {S(j)} {AM} ≡ readMem ({W2}) {AM}", f"readMem-mem {S(j)} ({W2}) {AM} refl"))
            for (Wn, Bn, Vn, off, prev) in ((W1, B2, V2, stj["addr"] + 8, None), ("nextPc " + Xj, B1, V1, stj["addr"], None)):
                pass
            side2 = f"{'inl' if stj['addr'] + 16 <= amoff else 'inr'} (omega {HX})"
            side1 = f"{'inl' if stj['addr'] + 8 <= amoff else 'inr'} (omega {HX})"
            ls.append((f"readMem ({W2}) {AM} ≡ readMem ({W1}) {AM}", f"readMem-apart ({W1}) ({B2}) ({V2}) {AM} (omega {HX}) (omega {HX}) ({side2})"))
            ls.append((f"readMem ({W1}) {AM} ≡ readMem (nextPc {Xj}) {AM}", f"readMem-apart (nextPc {Xj}) ({B1}) ({V1}) {AM} (omega {HX}) (omega {HX}) ({side1})"))
            ls.append((f"readMem (nextPc {Xj}) {AM} ≡ readMem {S(j - 1)} {AM}", f"readMem-mem (nextPc {Xj}) {S(j - 1)} {AM} refl"))
            cur = j - 1
        if cur != js:
            ls.append((f"readMem {S(cur)} {AM} ≡ readMem {S(js)} {AM}", f"readMem-mem {S(cur)} {S(js)} {AM} refl"))
        if init:
            sid = [n_ for n_, off, v in steps[0]["before"].slots if off == ma][0]
            ls.append((f"readMem s {AM} ≡ {mv.simp}", f"h.m{sid}"))
            E = steps[k - 1]["after"].reg(rr).simp if slot_addr is None else mv.simp
            L.append(f"pub {name} : {sig} {LHS} ≡ {E}")
            L.append(unf)
            L.append(f"{name} s{PS} h = " + " ∙ ".join(f"l{i}" for i in range(len(ls))))
            L.append("  where")
            for i, (ty, pf) in enumerate(ls):
                L.append(f"    l{i} : {ty}")
                L.append(f"    l{i} = {pf}")
            L.append("")
            return name
        B1, B2 = A1, A2
        V1, V2 = val(js, sst["d"][1]), val(js, sst["d"][2])
        W1 = f"writeMem (nextPc {X2}) ({B1}) ({V1})"
        W2 = f"writeMem ({W1}) ({B2}) ({V2})"
        ls.append((f"readMem {S(js)} {AM} ≡ readMem ({W2}) {AM}", f"readMem-mem {S(js)} ({W2}) {AM} refl"))
        if slot == 2:
            ls.append((f"readMem ({W2}) {AM} ≡ {P(V2)}", f"readMem-same ({W1}) ({B2}) ({V2}) (omega {HX}) (omega {HX})"))
            fin = V2
        else:
            ls.append((f"readMem ({W2}) {AM} ≡ readMem ({W1}) {AM}", f"readMem-below ({W1}) ({B1}) ({V2}) (omega {HX})"))
            ls.append((f"readMem ({W1}) {AM} ≡ {P(V1)}", f"readMem-same (nextPc {X2}) ({B1}) ({V1}) (omega {HX}) (omega {HX})"))
            fin = V1
        E = steps[k - 1]["after"].reg(rr).simp if slot_addr is None else mv.simp
        if vfact:
            ls.append((f"{P(fin)} ≡ {E}", f"{vfact} s{PS} h"))
        L.append(f"pub {name} : {sig} {LHS} ≡ {E}")
        L.append(unf)
        L.append(f"{name} s{PS} h = " + " ∙ ".join(f"l{i}" for i in range(len(ls))))
        L.append("  where")
        for i, (ty, pf) in enumerate(ls):
            L.append(f"    l{i} : {ty}")
            L.append(f"    l{i} = {pf}")
        L.append("")
        return name

    def final_facts():
        final_facts_body()

    def final_facts_body():
        sp_fact(n)
        written = {k: v for k, v in final.regs.items() if v is not None}
        for k in sorted(written):
            v = written[k]
            nm = f"{pre}R{k}"
            if getattr(v, "load", None):
                body = f"{ld_chain(v.load[0], k)} s{PS} h"
            else:
                body = f"omega {H}"
            L.extend([f"pub {nm} : {sig} {S(n)}.regs {k} ≡ {v.simp}", unf, f"{nm} s{PS} h = {body}", ""])
        last = steps[-1]
        if last["steps_kind"] not in ("ret", "retcall"):
            for ad in sorted({m[0] for m in final.mem if m[0] >= final.spoff}):
                ld_chain(n + 1, None, ad)
        if last["steps_kind"] == "ret":
            prev30 = reg_fact(n - 1, 30)
            E30 = steps[n - 2]["after"].reg(30).simp if n >= 2 else "s.regs 30"
            body = f"l0 ∙ {prev30} s{PS} h" if prev30 else "refl"
            L.extend([f"pub {pre}Pc : {sig} {S(n)}.pc ≡ {E30}", unf, f"{pre}Pc s{PS} h = {body}", "  where",
                      f"    l0 : {S(n)}.pc ≡ {S(n - 1)}.regs 30", "    l0 = refl", ""])
        L.extend([f"pub {pre}Code : (s : State) → {S(n)}.code ≡ s.code", unf, f"{pre}Code s = refl", ""])
        if not any(st["d"][0] == "stp" for st in steps):
            L.extend([f"pub {pre}MemSame : (s : State) → {S(n)}.mem ≡ s.mem", unf, f"{pre}MemSame s = refl", ""])
        # kept
        changed = sorted(k for k, v in written.items() if v.simp != f"s.regs {k}")
        restored = sorted(k for k, v in written.items() if v.simp == f"s.regs {k}")
        params = " ".join(f"→ i ≢ {k}" for k in changed)
        names = " ".join(f"n{k}" for k in changed)
        L.append(f"pub {pre}Kept : {sig} (i : ℕ) {params} → {S(n)}.regs i ≡ s.regs i")
        L.append(unf)
        falses = ", ".join([f"e{k}" for k in restored] + [f"(eqb-eq-false_iff i {k}).1 n{k}" for k in changed])
        if restored:
            L.append(f"{pre}Kept s{PS} h i {names} = kp{restored[0]} (eqb i {restored[0]}) refl")
            ind = "  "
            L.append("  where")
            for ix, k in enumerate(restored):
                L.append(f"{ind}  kp{k} : (d : Bool) → eqb i {k} ≡ d → {S(n)}.regs i ≡ s.regs i")
                L.append(f"{ind}  kp{k} true e = rw ((eqb-eq-true_iff i {k}).0 e) ({pre}R{k} s{PS} h)")
                if ix + 1 < len(restored):
                    L.append(f"{ind}  kp{k} false e{k} = kp{restored[ix + 1]} (eqb i {restored[ix + 1]}) refl")
                    L.append(f"{ind}    where")
                    ind += "    "
                else:
                    L.append(f"{ind}  kp{k} false e{k} = " + (f"rw ({falses}) refl" if falses else "refl"))
        else:
            L.append(f"{pre}Kept s{PS} h i {names} = " + (f"rw ({falses}) refl" if falses else "refl"))
        L.append("")
        # memory window
        stores = [st for st in steps if st["d"][0] == "stp"]
        if stores:
            lo = min(st["addr"] for st in stores)
            hi = max(st["addr"] for st in stores) + 16
            LO, HI = -lo, -hi
            low = f"s.sp - {LO}"
            upp = "s.sp" if HI == 0 else f"s.sp - {HI}"
            facts = []
            for j, st in enumerate(steps, 1):
                if st["d"][0] == "stp":
                    f = base_fact(j - 1, st["d"][3])
                    if f:
                        facts.append(f)
            facts = list(dict.fromkeys(facts))
            HXm = "(" + ", ".join(hint_list + [f"{f} s{PS} h" for f in facts]) + ")"
            L.append(f"pub {pre}Mem : {sig} (x : ℕ) → (x < {low} ⊎ {upp} ≤ x) → {S(n)}.mem x ≡ s.mem x")
            L.append(unf)
            for side, hyp in (("inl", "lo"), ("inr", "hi")):
                L.append(f"{pre}Mem s{PS} h x ({side} {hyp}) = mm{n}")
                L.append("  where")
                for j in range(0, n + 1):
                    if j == 0:
                        L.append(f"    mm0 : s.mem x ≡ s.mem x")
                        L.append("    mm0 = refl")
                        continue
                    st = steps[j - 1]
                    L.append(f"    mm{j} : {S(j)}.mem x ≡ s.mem x")
                    if st["d"][0] != "stp":
                        L.append(f"    mm{j} = mm{j - 1}")
                    else:
                        Xj = S(j - 1)
                        B1, B2 = addr_model(st, j)
                        V1, V2 = val(j, st["d"][1]), val(j, st["d"][2])
                        W1 = f"writeMem (nextPc {Xj}) ({B1}) ({V1})"
                        L.append(f"    mm{j} = mem-other ({W1}) ({B2}) ({V2}) x (λ hx. omega {HXm}) ∙ mem-other (nextPc {Xj}) ({B1}) ({V1}) x (λ hx. omega {HXm}) ∙ mm{j - 1}")
            L.append("")

    return L, reg_fact, final_facts, sp_fact


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
