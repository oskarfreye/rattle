#!/usr/bin/env python3
# Copyright 2026 Rattle Foundation contributors
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for antt/bench/cross/summarize.py."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import summarize as S  # noqa: E402


def row(system, case, wall_s, *, rep=1, maxrss_kb=10240, exit_code=0, detail=""):
    return {
        "system": system,
        "case": case,
        "rep": str(rep),
        "wall_s": str(wall_s),
        "user_s": str(wall_s),
        "sys_s": "0.01",
        "maxrss_kb": str(maxrss_kb),
        "exit": str(exit_code),
        "load1": "0.10",
        "detail": detail,
    }


def wall_table(md):
    """Parse the wall-time markdown table into {case: {system: cell}}."""
    wall_section = md.split("\n### Peak resident memory", 1)[0]
    table_lines = [line for line in wall_section.splitlines() if line.startswith("|")]
    header = [cell.strip() for cell in table_lines[0].strip("|").split("|")]
    systems = header[1:]
    out = {}
    for line in table_lines[2:]:
        cols = [cell.strip() for cell in line.strip("|").split("|")]
        out[cols[0]] = dict(zip(systems, cols[1:]))
    return out


class SummarizeTests(unittest.TestCase):
    def test_normal_subtraction_and_base_row(self):
        rows = [
            row("antt", "base", "0.10", rep=1),
            row("antt", "base", "0.20", rep=2),
            row("antt", "base", "0.30", rep=3),
            row("antt", "convn1M", "1.10", rep=1),
            row("antt", "convn1M", "1.20", rep=2),
            row("antt", "convn1M", "1.30", rep=3),
            row("lean", "base", "0.50", rep=1),
            row("lean", "convn1M", "2.00", rep=1),
        ]
        table = wall_table(S.summarize(rows))
        self.assertEqual(table["base"]["antt"], "0.200 [0.10–0.30] n=3")
        self.assertEqual(table["convn1M"]["antt"], "1.000 [1.10–1.30] n=3")
        self.assertEqual(table["base"]["lean"], "0.500 [0.50–0.50] n=1")
        self.assertEqual(table["convn1M"]["lean"], "1.500 [2.00–2.00] n=1")

    def test_missing_base_marks_raw_wall_time(self):
        rows = [
            row("antt", "convn1M", "1.10", rep=1),
            row("antt", "convn1M", "1.20", rep=2),
            row("antt", "convn1M", "1.30", rep=3),
            row("antt-real", "real-lib", "4.00", rep=1),
        ]
        table = wall_table(S.summarize(rows))
        self.assertEqual(
            table["convn1M"]["antt"],
            "raw 1.200 [1.10–1.30] n=3 (no base)",
        )
        self.assertEqual(
            table["real-lib"]["antt-real"],
            "raw 4.000 [4.00–4.00] n=1 (no base)",
        )

    def test_failed_base_marks_raw_wall_time_with_reason(self):
        rows = [
            row("antt", "base", "600.00", rep=1, exit_code=124),
            row("antt", "base", "600.00", rep=2, exit_code=124),
            row("antt", "convn1M", "1.40", rep=1),
            row("antt", "convn1M", "1.60", rep=2),
            row("antt", "convn1M", "2.00", rep=3, exit_code=2, detail="FAILED: boom"),
        ]
        table = wall_table(S.summarize(rows))
        self.assertEqual(table["base"]["antt"], "timeout")
        self.assertEqual(
            table["convn1M"]["antt"],
            "raw 1.500 [1.40–1.60] n=2 (base: timeout; 1× failed (exit 2))",
        )

    def test_negpath_family_base_failed_and_missing(self):
        rows = [
            row("antt", "antt_base", "0.25", rep=1),
            row("antt", "antt_nf_1000", "1.00", rep=1),
            row("cctt", "cctt_base", "12.00", rep=1, exit_code=137, detail="rsscap: killed"),
            row("cctt", "cctt_nf_1000", "2.25", rep=1),
            row("agda", "agda_conv_1000", "9.50", rep=1),
        ]
        table = wall_table(S.summarize(rows))
        self.assertEqual(table["antt_base"]["antt"], "0.250 [0.25–0.25] n=1")
        self.assertEqual(table["antt_nf_1000"]["antt"], "0.750 [1.00–1.00] n=1")
        self.assertEqual(table["cctt_base"]["cctt"], "out of memory")
        self.assertEqual(
            table["cctt_nf_1000"]["cctt"],
            "raw 2.250 [2.25–2.25] n=1 (cctt_base: out of memory)",
        )
        self.assertEqual(
            table["agda_conv_1000"]["agda"],
            "raw 9.500 [9.50–9.50] n=1 (no agda_base)",
        )

    def test_cli_reads_tsv_file(self):
        tsv = (
            "system\tcase\trep\twall_s\tuser_s\tsys_s\tmaxrss_kb\texit\tload1\tdetail\n"
            "antt\tbase\t1\t0.50\t0.40\t0.05\t10240\t124\t0.10\t\n"
            "antt\tconvn1M\t1\t1.50\t1.40\t0.05\t20480\t0\t0.10\tok\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.tsv"
            path.write_text(tsv, encoding="utf-8")
            done = subprocess.run(
                [sys.executable, "-B", str(HERE / "summarize.py"), str(path)],
                check=True,
                capture_output=True,
                text=True,
            )
        table = wall_table(done.stdout)
        self.assertEqual(table["base"]["antt"], "timeout")
        self.assertEqual(
            table["convn1M"]["antt"],
            "raw 1.500 [1.50–1.50] n=1 (base: timeout)",
        )
        self.assertIn("| convn1M | 20 |", done.stdout)


if __name__ == "__main__":
    unittest.main()
