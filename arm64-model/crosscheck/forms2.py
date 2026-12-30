# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Forms of our model that ../oracle/compare.py does not have, and variants of its forms that a
processor test cannot observe (SP as a destination, SP as the base of a load or store).

Encodings follow the Arm Architecture Reference Manual (DDI 0487), chapter C4 "A64 instruction
set encoding"; ../A64/Decode.lean decodes every word made here (the oracle prints the
decoding, and `diff.py cmp` shows it in each difference)."""

M64 = 2**64 - 1


def build(compare):
    rnd = compare.rnd
    Case = compare.Case
    blank, xr, ANY, USABLE = compare.blank, compare.xr, compare.ANY, compare.USABLE
    amount, value = compare.amount, compare.value
    F = {}

    def reg(sp_ok=True):
        return rnd.choice(ANY if sp_ok else list(range(31)))

    def edge_pair(x, rn, rm):
        """Make Rn, Rm a pair that sits on a carry or overflow boundary half of the time."""
        if rnd.random() < .5 and 31 not in (rn, rm) and rn != rm:
            b = rnd.choice([1, M64, 2**63, 2**63 - 1, 0, rnd.getrandbits(64)])
            a = rnd.choice([(-b) & M64, (-b - 1) & M64, (b - 1) & M64, b, (2**63 - b) & M64, 0, M64])
            x[rm], x[rn] = f"{b:x}", f"{a:x}"

    def three(name, base, text, extra=None):
        def make():
            x = blank()
            rd, rn, rm = reg(), reg(), reg()
            edge_pair(x, rn, rm)
            if extra == "shift":  # the amount comes from a register: 0, 63, 64, 65, big
                if rm != 31:
                    x[rm] = f"{rnd.choice([0, 1, 31, 32, 63, 64, 65, 127, 128, M64, rnd.getrandbits(64)]):x}"
            return Case(name, base | rm << 16 | rn << 5 | rd, f"{text} {xr(rd)}, {xr(rn)}, {xr(rm)}", x, rnd.randrange(16))
        F[name] = make

    for name, base, text in [("adc", 0x9A000000, "adc"), ("adcs", 0xBA000000, "adcs"), ("sbc", 0xDA000000, "sbc"),
                             ("sbcs", 0xFA000000, "sbcs"), ("udiv", 0x9AC00800, "udiv"), ("sdiv", 0x9AC00C00, "sdiv"),
                             ("umulh", 0x9BC07C00, "umulh"), ("smulh", 0x9B407C00, "smulh")]:
        three(name, base, text)
    for name, base, text in [("lslv", 0x9AC02000, "lsl"), ("lsrv", 0x9AC02400, "lsr"), ("asrv", 0x9AC02800, "asr"),
                             ("rorv", 0x9AC02C00, "ror")]:
        three(name, base, text, "shift")
    # RORV with sf=0 (32-bit): our model decodes this one 32-bit word form
    three("rorvW", 0x1AC02C00, "ror(w)", "shift")

    def two(name, base, text):
        def make():
            x = blank()
            rd, rn = reg(), reg()
            return Case(name, base | rn << 5 | rd, f"{text} {xr(rd)}, {xr(rn)}", x, rnd.randrange(16))
        F[name] = make

    for name, base, text in [("rbit", 0xDAC00000, "rbit"), ("rev", 0xDAC00C00, "rev"), ("clz", 0xDAC01000, "clz"),
                             ("rev16W", 0x5AC00400, "rev16(w)"), ("revW", 0x5AC00800, "rev(w)")]:
        two(name, base, text)

    def orn():
        x = blank()
        rd, rn, rm, amt = reg(), reg(), reg(), amount(64)
        return Case("ornReg", 0xAA200000 | rm << 16 | amt << 10 | rn << 5 | rd, f"orn {xr(rd)}, {xr(rn)}, {xr(rm)}, lsl #{amt}", x, rnd.randrange(16))
    F["ornReg"] = orn

    def madd(name, base):
        def make():
            x = blank()
            rd, rn, rm, ra = reg(), reg(), reg(), reg()
            return Case(name, base | rm << 16 | ra << 10 | rn << 5 | rd, f"{name} {xr(rd)}, {xr(rn)}, {xr(rm)}, {xr(ra)}", x, rnd.randrange(16))
        F[name] = make
    madd("madd", 0x9B000000)
    madd("msub", 0x9B008000)

    def bitfield(name, base):
        def make():
            x = blank()
            rd, rn = reg(), reg()
            immr, imms = rnd.choice([0, 1, 63, 32, rnd.randrange(64)]), rnd.choice([0, 1, 63, 31, 7, 15, rnd.randrange(64)])
            return Case(name, base | immr << 16 | imms << 10 | rn << 5 | rd, f"{name} {xr(rd)}, {xr(rn)}, #{immr}, #{imms}", x, rnd.randrange(16))
        F[name] = make
    bitfield("ubfm", 0xD3400000)
    bitfield("sbfm", 0x93400000)

    def csel(name, base):
        def make():
            x = blank()
            rd, rn, rm, c = reg(), reg(), reg(), rnd.randrange(16)
            return Case(name, base | rm << 16 | c << 12 | rn << 5 | rd, f"{name} {xr(rd)}, {xr(rn)}, {xr(rm)}, {compare.CONDS[c]}", x, rnd.randrange(16))
        F[name] = make
    csel("csel", 0x9A800000)
    csel("csinc", 0x9A800400)

    def movn():
        rd, hw, i = reg(), rnd.randrange(4), compare.imm16()
        return Case("movN", 0x92800000 | hw << 21 | i << 5 | rd, f"movn {xr(rd)}, #{i:#x}, lsl #{16 * hw}", blank(), rnd.randrange(16))
    F["movN"] = movn

    def adr():
        rd, imm = reg(), rnd.choice([0, 1, 2, 3, 0xFFFFF, rnd.getrandbits(21)])  # imm21 is read as unsigned by our model
        lo, hi = imm & 3, imm >> 2
        return Case("adr", 0x10000000 | lo << 29 | hi << 5 | rd, f"adr {xr(rd)}, #imm21={imm:#x}", blank(), rnd.randrange(16))
    F["adr"] = adr

    def imm_high(name, base):
        def make():
            x = blank()
            rd, rn, imm = reg(), reg(), rnd.choice([0, 1, 4095, rnd.getrandbits(12)])
            return Case(name, base | imm << 10 | rn << 5 | rd, f"{name.replace('High', '')} {xr(rd)}, {xr(rn)}, #{imm}, lsl #12", x, rnd.randrange(16))
        F[name] = make
    imm_high("addImmHigh", 0x91400000)
    imm_high("subImmHigh", 0xD1400000)

    # ---- the processor test cannot observe SP as a destination; here both models show it
    def spd(name, maker):
        def make():
            old, real_blank = compare.USABLE, compare.blank
            def blank_with_real_usable():
                compare.USABLE = old
                try:
                    return real_blank()
                finally:
                    compare.USABLE = compare.ANY
            compare.USABLE, compare.blank = compare.ANY, blank_with_real_usable
            try:
                c = maker()
            finally:
                compare.USABLE, compare.blank = old, real_blank
            c.form = name
            return c
        F[name] = make
    for op, imm_op, reg_op in [("add", 0x91, 0x8B), ("sub", 0xD1, 0xCB)]:
        spd(f"{op}_imm_spd", compare.sum_imm(op, imm_op << 24, 0))
        spd(f"{op}_ext_spd", compare.sum_ext(op, reg_op << 24 | 0x200000, 0))
    for op, base in [("and", 0x92000000), ("orr", 0xB2000000), ("eor", 0xD2000000)]:
        spd(f"{op}_imm_spd", compare.logic_imm(op, base, 0))

    # ---- loads and stores
    def mem_addr(x, rn, width, off=0, unaligned_ok=True):
        """Put the base so that base+off lands in the data and `width` bytes fit."""
        at = rnd.choice([0, 8, 16, 128, 256 - width, rnd.randrange(256 - width + 1), rnd.randrange((256 - width) // width + 1) * width])
        if not unaligned_ok:
            at -= at % width
        x[rn] = f"D+{at - off}"

    def sp_case(c, at):
        c.sp = f"D+{at}"
        return c

    for name, base, idxs in [("ldr_sp", 0xF9400000 | 31 << 5, None), ("str_sp", 0xF9000000 | 31 << 5, None)]:
        def make(name=name, base=base):
            x = blank()
            rt = reg()
            off = rnd.choice([0, 1, 2, 31]) * 8
            at = rnd.choice([0, 8, 16, 128, 240, 7, 9])  # last two are not 16-aligned
            c = Case(name, base | off // 8 << 10 | rt, f"{name[:3]} {xr(rt)}, [sp, #{off}]", x, rnd.randrange(16))
            return sp_case(c, at - off)
        F[name] = make

    def pair_sp(mnemonic, load, idx):
        suffix = {1: "post", 2: "off", 3: "pre"}[idx]

        def make():
            x = blank()
            while True:
                rt, rt2 = reg(), reg()
                if not (load and rt == rt2):
                    break
            imm7 = rnd.choice([0, 1, -1, 3, -4, rnd.randrange(-8, 8)])
            off = imm7 * 8
            at = rnd.choice([64, 128, 16, 8])
            base_at = at if idx == 1 else at - off
            c = Case(f"{mnemonic}_sp_{suffix}", 0xA8000000 | idx << 23 | load << 22 | (imm7 & 0x7F) << 15 | rt2 << 10 | 31 << 5 | rt,
                     f"{mnemonic} {xr(rt)}, {xr(rt2)}, [sp...]", x, rnd.randrange(16))
            return sp_case(c, base_at)
        return make
    for idx, how in ((1, "post"), (2, "off"), (3, "pre")):
        F[f"ldp_sp_{how}"] = pair_sp("ldp", 1, idx)
        F[f"stp_sp_{how}"] = pair_sp("stp", 0, idx)

    # ldrb/ldrh/ldr w and strb/strh/str w, unsigned offset; size 0, 1, 2
    def part(name, base):
        def make():
            x = blank()
            size = rnd.randrange(3)
            width = 1 << size
            rt, rn = reg(), rnd.choice(USABLE)
            imm = rnd.choice([0, 1, 2, 4095, rnd.randrange(64)])
            mem_addr(x, rn, width, imm * width)
            return Case(name, base | size << 30 | imm << 10 | rn << 5 | rt, f"{name} size={size} {xr(rt)}, [{xr(rn)}, #{imm * width}]", x, rnd.randrange(16))
        F[name] = make
    part("ldrPart", 0x39400000)
    part("strPart", 0x39000000)

    def unscaled(name, base):  # LDUR/STUR, imm9 signed
        def make():
            x = blank()
            size = rnd.randrange(4)
            width = 1 << size
            rt, rn = reg(), rnd.choice(USABLE)
            imm9 = rnd.choice([0, 1, -1, 255, -256, rnd.randrange(-256, 256)])
            mem_addr(x, rn, width, imm9)
            return Case(name, base | size << 30 | (imm9 & 0x1FF) << 12 | rn << 5 | rt, f"{name} size={size} {xr(rt)}, [{xr(rn)}, #{imm9}]", x, rnd.randrange(16))
        F[name] = make
    unscaled("ldur", 0x38400000)
    unscaled("stur", 0x38000000)

    def acqrel(name, base):  # LDAR / STLR: the address must be aligned
        def make():
            x = blank()
            size = rnd.randrange(4)
            width = 1 << size
            rt, rn = reg(), rnd.choice(USABLE)
            mem_addr(x, rn, width, 0, unaligned_ok=rnd.random() < .2)
            return Case(name, base | size << 30 | rn << 5 | rt, f"{name} size={size} {xr(rt)}, [{xr(rn)}]", x, rnd.randrange(16))
        F[name] = make
    acqrel("ldar", 0x08DFFC00)
    acqrel("stlr", 0x089FFC00)

    def atomic(name, base):
        def make():
            x = blank()
            size = rnd.randrange(4)
            width = 1 << size
            rs, rt, rn = reg(), reg(), rnd.choice(USABLE)
            mem_addr(x, rn, width, 0, unaligned_ok=rnd.random() < .2)
            return Case(name, base | size << 30 | rs << 16 | rn << 5 | rt, f"{name} size={size} {xr(rs)}, {xr(rt)}, [{xr(rn)}]", x, rnd.randrange(16))
        F[name] = make
    for name, base in [("ldaddal", 0x38E00000), ("ldclral", 0x38E01000), ("ldeoral", 0x38E02000), ("ldsetal", 0x38E03000),
                       ("ldsmaxal", 0x38E04000), ("ldsminal", 0x38E05000), ("ldumaxal", 0x38E06000), ("lduminal", 0x38E07000),
                       ("swpal", 0x38E08000), ("casal", 0x08E0FC00)]:
        atomic(name, base)

    # ---- register branches and the words without operands
    def br(name, base):
        def make():
            x = blank()
            rn = rnd.choice(USABLE)
            x[rn] = f"C+{rnd.choice([i for i in range(500) if i != 256])}"
            return Case(name, base | rn << 5, f"{name} {xr(rn)}", x, rnd.randrange(16))
        F[name] = make
    br("br", 0xD61F0000)
    br("blr", 0xD63F0000)

    def fixed(name, word):
        F[name] = lambda: Case(name, word, name, blank(), rnd.randrange(16))
    fixed("nop", 0xD503201F)
    fixed("yield", 0xD503203F)
    fixed("dmbIsh", 0xD5033BBF)
    # ---- addresses that are not mapped, or only partly: our model reads zeros and writes where it
    # likes, theirs faults. README.md of arm64-model lists faults as out of scope; this shows it.
    def far(name, base, straddle):
        def make():
            x = blank()
            rt, rn = reg(), rnd.choice(USABLE)
            at = rnd.choice([252, 253, 255, 250]) if straddle else rnd.choice([256, 4096, 0x1000000, -8, -1])
            x[rn] = f"D+{at}"
            return Case(name, base | rn << 5 | rt, f"{name[:3]} {xr(rt)}, [{xr(rn)}]", x, rnd.randrange(16))
        F[name] = make
    far("ldr_unmapped", 0xF9400000, False)
    far("str_unmapped", 0xF9000000, False)
    far("ldr_straddle", 0xF9400000, True)
    far("str_straddle", 0xF9000000, True)

    # ---- floating point and the three vector forms (the registers v0 to v31 travel with the case)
    F32 = [0, 0x80000000, 0x3F800000, 0xBF800000, 0x7F800000, 0xFF800000, 0x7FC00000, 0xFFC00000, 0x7F800001,
           0xFF800001, 0x7FA00000, 1, 0x80000001, 0x007FFFFF, 0x00800000, 0x7F7FFFFF, 0xFF7FFFFF, 0x3F000000,
           0x3FC00000, 0x40200000, 0x4EFFFFFF, 0x4F000000, 0xCF000000, 0xCF000001, 0x5F000000, 0x5F800000,
           0xDF000000, 0x4B000000, 0x4B800001, 0x3F7FFFFF, 0xBF000000, 0x7FC00123]
    F64 = [0, 1 << 63, 0x3FF0000000000000, 0xBFF0000000000000, 0x7FF0000000000000, 0xFFF0000000000000,
           0x7FF8000000000000, 0xFFF8000000000000, 0x7FF0000000000001, 0xFFF0000000000001, 0x7FF4000000000000,
           1, (1 << 63) | 1, 0x000FFFFFFFFFFFFF, 0x0010000000000000, 0x7FEFFFFFFFFFFFFF, 0xFFEFFFFFFFFFFFFF,
           0x3FE0000000000000, 0x3FF8000000000000, 0x4004000000000000, 0x43DFFFFFFFFFFFFF, 0x43E0000000000000,
           0xC3E0000000000000, 0xC3E0000000000001, 0x43F0000000000000, 0x4330000000000000, 0x4340000000000001,
           0x3FEFFFFFFFFFFFFF, 0x7FF8000000000123, 0x47EFFFFFE0000000, 0x47F0000000000000, 0x36A0000000000000]
    I64 = [0, 1, M64, 2**63, 2**63 - 1, 2**31, 2**31 - 1, 2**32 - 1, 2**32, (1 << 24) + 1, (1 << 53) + 1, 2**64 - 2, 12345]

    def fval(double):
        r = rnd.random()
        junk = rnd.getrandbits(128)
        if double:
            v = rnd.choice(F64) if r < .8 else rnd.getrandbits(64)
            return (junk & ~(2**64 - 1)) | v if rnd.random() < .5 else v
        v = rnd.choice(F32) if r < .8 else rnd.getrandbits(32)
        return (junk & ~(2**32 - 1)) | v if rnd.random() < .5 else v

    def vcase(form, word, text, double=False, which=(), ints=False):
        x = blank()
        if ints:
            for i in range(30):
                if rnd.random() < .5:
                    x[i] = f"{rnd.choice(I64):x}"
        c = Case(form, word, text, x, rnd.randrange(16))
        v = [rnd.getrandbits(128) if rnd.random() < .3 else 0 for _ in range(32)]
        for r in which:
            v[r] = fval(double)
        c.v = v
        return c

    def vreg3(name, base):
        def make():
            double = rnd.random() < .5
            rd, rn, rm = rnd.randrange(32), rnd.randrange(32), rnd.randrange(32)
            return vcase(name, base | double << 22 | rm << 16 | rn << 5 | rd, f"{name} {'d' if double else 's'}{rd}, {rn}, {rm}", double, (rn, rm))
        F[name] = make
    for name, base in [("fadd", 0x1E202800), ("fsub", 0x1E203800), ("fmul", 0x1E200800), ("fdiv", 0x1E201800),
                       ("fmax", 0x1E204800), ("fmin", 0x1E205800), ("fmaxnm", 0x1E206800), ("fminnm", 0x1E207800)]:
        vreg3(name, base)

    def vreg2(name, base):
        def make():
            double = rnd.random() < .5
            rd, rn = rnd.randrange(32), rnd.randrange(32)
            return vcase(name, base | double << 22 | rn << 5 | rd, f"{name} {'d' if double else 's'}{rd}, {rn}", double, (rn,))
        F[name] = make
    for name, base in [("fabs", 0x1E20C000), ("fneg", 0x1E214000), ("fsqrt", 0x1E21C000), ("frintn", 0x1E244000),
                       ("frintp", 0x1E24C000), ("frintm", 0x1E254000), ("frintz", 0x1E25C000), ("frinta", 0x1E264000)]:
        vreg2(name, base)

    def fmadd():
        double = rnd.random() < .5
        rd, rn, rm, ra = (rnd.randrange(32) for _ in range(4))
        return vcase("fmadd", 0x1F000000 | double << 22 | rm << 16 | ra << 10 | rn << 5 | rd, f"fmadd {rd}, {rn}, {rm}, {ra}", double, (rn, rm, ra))
    F["fmadd"] = fmadd

    def fcmp():
        double = rnd.random() < .5
        rn, rm = rnd.randrange(32), rnd.randrange(32)
        return vcase("fcmp", 0x1E202000 | double << 22 | rm << 16 | rn << 5, f"fcmp {rn}, {rm}", double, (rn, rm))
    F["fcmp"] = fcmp

    def fcvt(name, base, from_double):
        def make():
            rd, rn = rnd.randrange(32), rnd.randrange(32)
            return vcase(name, base | rn << 5 | rd, f"{name} {rd}, {rn}", from_double, (rn,))
        F[name] = make
    # our model names both directions `fcvt`; the first is single to double, the second double to single
    fcvt("fcvt_s2d", 0x1E22C000, False)
    fcvt("fcvt_d2s", 0x1E624000, True)

    def fmov(name, base, to_fp, wide):
        def make():
            rd, rn = (rnd.randrange(32), rnd.choice(ANY)) if to_fp else (rnd.choice(ANY), rnd.randrange(32))
            c = vcase(name, base | rn << 5 | rd, f"{name} {rd}, {rn}", wide, () if to_fp else (rn,), ints=True)
            return c
        F[name] = make
    fmov("fmovTo_d", 0x9E670000, True, True)
    fmov("fmovTo_s", 0x1E270000, True, False)
    fmov("fmovFrom_d", 0x9E660000, False, True)
    fmov("fmovFrom_s", 0x1E260000, False, False)

    def conv(name, base, to_int):
        def make():
            wide, double = rnd.random() < .5, rnd.random() < .5
            if to_int:
                rd, rn = rnd.choice(ANY), rnd.randrange(32)
                return vcase(name, base | wide << 31 | double << 22 | rn << 5 | rd, f"{name} {xr(rd)}, {rn}", double, (rn,), ints=True)
            rd, rn = rnd.randrange(32), rnd.choice(ANY)
            return vcase(name, base | wide << 31 | double << 22 | rn << 5 | rd, f"{name} {rd}, {xr(rn)}", double, (), ints=True)
        F[name] = make
    conv("fcvtzs", 0x1E380000, True)
    conv("fcvtzu", 0x1E390000, True)
    conv("scvtf", 0x1E220000, False)
    conv("ucvtf", 0x1E230000, False)

    def vec(name, base):
        def make():
            rd, rn = rnd.randrange(32), rnd.randrange(32)
            c = vcase(name, base | rn << 5 | rd, f"{name} v{rd}, v{rn}")
            c.v[rn] = rnd.choice([0, M64, 0x0102030405060708, rnd.getrandbits(128), (1 << 128) - 1, 0x80808080808080808080808080808080])
            return c
        F[name] = make
    vec("cnt", 0x0E205800)
    vec("addv", 0x0E31B800)
    vec("umov", 0x0E013C00)
    return F
