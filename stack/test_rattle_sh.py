#!/usr/bin/env python3
"""rattle.sh fails when a crate that was asked for is not built. Run: python3 -B stack/test_rattle_sh.py

A stand-in takes the place of the compiler: it refuses the crate named in REFUSE and accepts every other."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "rattle.sh"
STAND_IN = """#!/bin/sh
while [ $# -gt 0 ]; do
  [ "$1" = --crate-name ] && [ "$2" = "$REFUSE" ] && { echo "error: refused by the stand-in"; exit 1; }
  shift
done
"""


class Blocked(unittest.TestCase):
    def build_server(self, folder, out):
        package = Path(folder, "package")
        (package / "std").mkdir(parents=True)
        (package / "std" / "std.rti").touch()
        compiler = package / "rattle"
        compiler.write_text(STAND_IN, newline="\n")
        compiler.chmod(0o755)
        env = dict(os.environ, REFUSE="runtime", STACK_OUT=str(out))
        return subprocess.run(["bash", str(SCRIPT), str(package), "server"], env=env, capture_output=True, text=True)

    def test_a_crate_blocked_by_one_below_fails_the_run(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder, "test outputs", "nested")
            run = self.build_server(folder, out)
            self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
            self.assertIn("ERROR: server: not built, since runtime does not build: error: refused by the stand-in", run.stdout)
            self.assertNotIn("everything is as listed", run.stdout)
            self.assertEqual((out / "log" / "runtime.lib").read_text().strip(), "failed")

    def test_an_output_file_stops_the_run_before_the_first_build(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder, "out")
            out.touch()
            run = self.build_server(folder, out)
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertNotIn("== libraries", run.stdout)

    def test_the_run_fails_if_it_cannot_record_a_blocked_library(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder, "out")
            (out / "log" / "server.lib").mkdir(parents=True)
            run = self.build_server(folder, out)
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertNotIn("everything is as listed", run.stdout)

    def test_a_trailing_newline_cannot_redirect_the_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            other = Path(folder, "out")
            other.mkdir()
            run = self.build_server(folder, Path(folder, "out\n"))
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
            self.assertNotIn("== libraries", run.stdout)
            self.assertEqual(list(other.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
