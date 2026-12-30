#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Plants wrong lines in a copy of our model, one at a time, and requires the cross-check to find each.

    plant.py [--count N] [--seed S] [--only NAME ...]

A comparison that has never failed has not shown that it can. Each bug is one edited line of a
file of `A64/`, in a copy that is built on the build machine as its own `a64-diff` and run on
the same cases as the real model against DeepMind's model. The bug counts as found when one of the
forms it can reach reports a difference that the unplanted model does not have. Exit status 0 when
all are found. Runs on the PC; the container commands are those of `run.sh` and `build.sh`."""
import argparse, io, os, re, subprocess, sys, tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.dirname(HERE)
ROOT = os.environ.get("REPO_ROOT") or os.path.dirname(MODEL)
BASH = os.environ.get("BASH_EXE", "bash")  # on Windows set it to Git Bash: the PATH may name WSL first
DOCKER = [BASH, os.path.join(ROOT, ".dev", "vm", "docker.sh")]

# name, what it is, file, old text, new text, the forms that can show it
BUGS = [
    ("carry", "the carry flag of ADDS and SUBS misses a sum of exactly 2^64",
     "Exec.lean", "c := a.toNat + b.toNat + cin ≥ 2 ^ 64,", "c := a.toNat + b.toNat + cin > 2 ^ 64,",
     {"adds_imm", "adds_reg", "adds_ext", "subs_imm", "subs_reg", "subs_ext", "adcs", "sbcs"}),
    ("shift63", "LSL by a register takes the amount modulo 63 where it is 64",
     "Exec.lean", "(readReg s rn <<< ((readReg s rm).toNat % 64))", "(readReg s rn <<< ((readReg s rm).toNat % 63))",
     {"lslv"}),
    ("sxtw", "SXTW in an extended register is a zero extension",
     "Exec.lean", "| 6 => (w.setWidth 32).signExtend 64", "| 6 => (w.setWidth 32).setWidth 64",
     {"add_ext", "adds_ext", "sub_ext", "subs_ext", "add_ext_spd", "sub_ext_spd"}),
    ("ldp8", "LDP reads its second register 4 bytes after the first, not 8",
     "Exec.lean", "rt2 (readMem s (addr + 8))", "rt2 (readMem s (addr + 4))",
     {"ldp_post", "ldp_off", "ldp_pre", "ldp_sp_post", "ldp_sp_off", "ldp_sp_pre"}),
    ("fmin0", "FMIN of +0 and -0 gives +0 where the manual says -0",
     "Float.lean", "(if t.rank x == t.rank y then x ||| y else if t.rank x < t.rank y then x else y)",
     "(if t.rank x == t.rank y then x &&& y else if t.rank x < t.rank y then x else y)",
     {"fmin"}),
    ("nosp", "the SP alignment check of a load or store is taken out again",
     "Exec.lean", "if spFault s i then none else some (exec s i)", "some (exec s i)",
     {"ldr_sp", "str_sp", "ldp_sp_post", "ldp_sp_off", "ldp_sp_pre", "stp_sp_post", "stp_sp_off", "stp_sp_pre"}),
]


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", **kw)


def differ_counts(report):
    out = {}
    for line in report.splitlines():
        m = re.match(r"\s+(\S+)\s+\d+ agree, (\d+) differ", line)
        if m:
            out[m.group(1)] = int(m.group(2))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=300)
    ap.add_argument("--seed", type=int, default=5)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--out", default=os.path.join(HERE, "plant-out"))
    a = ap.parse_args()
    found = total = 0
    base = None
    for name, what, source, old, new, forms in BUGS:
        if a.only and name not in a.only:
            continue
        total += 1
        path = os.path.join(MODEL, "A64", source)
        text = open(path, encoding="utf-8").read()
        if text.count(old) != 1:
            sys.exit(f"the line for `{name}` is not in {source} exactly once: {old}")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as t:
            for dp, dn, fn in os.walk(MODEL):
                dn[:] = [d for d in dn if d not in (".lake", "__pycache__", "plant-out", "out", "work")]
                for f in fn:
                    full = os.path.join(dp, f)
                    arc = os.path.join("arm64-model", os.path.relpath(full, MODEL)).replace(os.sep, "/")
                    data = open(full, "rb").read()
                    if full == path:
                        data = text.replace(old, new).encode("utf-8")
                    ti = tarfile.TarInfo(arc)
                    ti.size = len(data)
                    ti.mode = 0o644
                    t.addfile(ti, io.BytesIO(data))
        build = (f"rm -rf /v/plants/{name} && mkdir -p /v/plants/{name} && cd /v/plants/{name} && tar -x && "
                 "export PATH=/opt/lean/lean-4.33.1-linux/bin:$PATH && cd arm64-model/crosscheck/ours && lake build a64-diff 2>&1 | tail -3")
        b = subprocess.run(DOCKER + ["run", "--rm", "-i", "--network", "none", "--cpus", "4", "--cpu-shares", "128", "-m", "8g",
                                     "-v", "leanarm:/opt/lean", "-v", "w25-arm64cmp:/v", "fp-ubuntu24:py3", "bash", "-c", build],
                           input=buf.getvalue(), capture_output=True)
        if b"Build completed" not in b.stdout:
            sys.exit(f"the planted model `{name}` did not build:\n{b.stdout.decode()[-2000:]}{b.stderr.decode()[-1000:]}")
        env = dict(os.environ, OURS_BIN=f"/v/plants/{name}/arm64-model/crosscheck/ours/.lake/build/bin/a64-diff", REPO_ROOT=ROOT)
        r = run([BASH, os.path.join(HERE, "run.sh"), os.path.join(a.out, name), "--count", str(a.count), "--seed", str(a.seed),
                 "--form", *sorted(forms)], env=env)
        counts = differ_counts(r.stdout)
        hit = {f: c for f, c in counts.items() if f in forms and c}
        ok = bool(hit)
        found += ok
        first = next((l for l in r.stdout.splitlines() if l.startswith("DIFFERENCE")), "no difference printed")
        print(f"{'FOUND ' if ok else 'MISSED'} {name}: {what}\n         forms with differences: {hit or 'none'}\n         {first[:170]}", flush=True)
    print(f"{found} of {total} planted bugs found")
    return 0 if found == total else 1


if __name__ == "__main__":
    sys.exit(main())
