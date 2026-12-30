#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of the tools that keep recorded x86-64 runs for the AnTT replay (x86-model/x86-compare/antt/tools): a made-up recording goes
through sample.py and gen_cases.py, which must keep every run whole and the same each time. Run: python3 -I .github/scripts/test_model_antt.py"""
import os
import struct
import subprocess
import sys
import tempfile
import unittest

TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "x86-model", "x86-compare", "antt", "tools")
STATE, RECORD = 920, 8 + 2 * 920


def run(script, *args):
    return subprocess.run([sys.executable, "-I", os.path.join(TOOLS, script), *args], capture_output=True, text=True, check=True).stdout


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def write_bytes(path, data):
    with open(path, "wb") as f:
        f.write(data)


def state(seed):
    b = bytearray(STATE)
    for i in range(16):
        b[8 * i:8 * i + 8] = (seed * 1000 + i).to_bytes(8, "little")
    b[128:136] = (0x20000800 + seed).to_bytes(8, "little")
    b[136:144] = (0x246).to_bytes(8, "little")
    b[144:148] = (0x1F80).to_bytes(4, "little")
    return bytes(b)


class Sample(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        self.forms = os.path.join(d, "forms.tsv")
        names = ["optimizing Alu Add W32", "optimizing Alu Sub W32", "baseline Move", "optimizing Shift Shl W32"]
        write_text(self.forms, "".join(f"{n}\t4801d8\tcompare\n" for n in names))
        self.records = os.path.join(d, "records")
        body = b"".join(struct.pack("<II", line, 0xFFFFFFFF) + state(line * 4 + k) + state(line * 4 + k + 1)
                        for line in range(4) for k in range(3))
        write_bytes(self.records, b"\0" * 32 + body)

    def tearDown(self):
        self.dir.cleanup()

    def test_sample_is_the_same_each_time_and_has_a_run_of_each_group(self):
        a, b = (os.path.join(self.dir.name, x) for x in ("a.tsv", "b.tsv"))
        run("sample.py", self.forms, self.records, a, "--seed", "7", "--count", "6")
        run("sample.py", self.forms, self.records, b, "--seed", "7", "--count", "6")
        self.assertEqual(read(a), read(b))
        rows = [r.split("\t") for r in read(a).split("\n") if r and not r.startswith("#")]
        self.assertEqual(len(rows), 6)
        groups = {" ".join(r[2].split()[:2]) for r in rows}
        self.assertEqual(groups, {"optimizing Alu", "baseline Move", "optimizing Shift"})
        for r in rows:
            self.assertEqual((len(r[5]), len(r[6])), (2 * STATE, 2 * STATE))

    def test_must_runs_are_kept(self):
        must = os.path.join(self.dir.name, "must")
        write_text(must, "3 2\n")
        out = os.path.join(self.dir.name, "s.tsv")
        run("sample.py", self.forms, self.records, out, "--count", "4", "--must", must)
        self.assertIn("\n3\t2\t", read(out))

    def test_cases_hold_what_was_recorded_and_tamper_changes_the_result(self):
        s = os.path.join(self.dir.name, "s.tsv")
        run("sample.py", self.forms, self.records, s, "--count", "5")
        plain, tampered = (os.path.join(self.dir.name, x) for x in ("p.antt", "t.antt"))
        self.assertEqual(run("gen_cases.py", "--sample", s, plain, "--amd").split()[0], "5")
        run("gen_cases.py", "--sample", s, tampered, "--amd", "--tamper")
        p, t = read(plain), read(tampered)
        self.assertEqual(p.count(" = refl"), 5)
        self.assertNotEqual(p, t)
        self.assertIn("check true", p)
        self.assertNotIn("\r", p)

    def test_cases_from_the_recording_and_from_the_sample_agree(self):
        s = os.path.join(self.dir.name, "s.tsv")
        run("sample.py", self.forms, self.records, s, "--count", "12")
        a, b = (os.path.join(self.dir.name, x) for x in ("a.antt", "b.antt"))
        run("gen_cases.py", "--sample", s, a)
        run("gen_cases.py", self.forms, self.records, b, "--inputs", "0,1,2")
        self.assertEqual(read(a), read(b))


if __name__ == "__main__":
    unittest.main()
