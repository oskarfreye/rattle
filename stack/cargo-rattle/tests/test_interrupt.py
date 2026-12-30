# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for Ctrl+C in `doctor`, `bench` and `test --doc`: one word, exit status 130, and nothing left running.

Each test runs the real script in a session of its own and sends SIGINT to its group, as a terminal does.
The compiler is a shell script that writes its process id and then waits, and it ignores the signal: what runs has to be stopped.

Run: python3 -m unittest discover -s tests -v
"""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_cargo_rattle import cargo_rattle

SCRIPT = Path(__file__).resolve().parent.parent / "cargo-rattle"
MANIFEST = '{"name": "tiny", "version": "0.1.0", "crates": {"tiny": {"path": ".", "deps": ["std"]}}}'


def runs(pid):
    """Whether the process still runs. One that has ended and waits for its parent (`Z`) does not."""
    state = subprocess.run(["ps", "-o", "state=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


@unittest.skipIf(os.name == "nt" or shutil.which("ps") is None, "needs a POSIX shell, process groups and ps")
class Interrupt(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name).resolve()
        self.started = self.tmp / "started"
        self.compiler = self.tmp / "compiler"
        std = self.compiler / cargo_rattle._std_name(self.compiler)  # the script runs as this system: a Mac's has other files
        for name in ("core", "alloc", "std"):
            file = cargo_rattle._std_marker(std, name)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"")
        exe = self.compiler / "rattle"
        exe.write_text('#!/bin/sh\n[ "$1" = build ] || { echo usage; exit 0; }\ntrap "" INT\necho $$ >> "%s"\nexec sleep 60\n' % self.started, encoding="utf-8")
        exe.chmod(0o755)
        self.package = self.tmp / "tiny"
        for name in ("benches", "src"):
            (self.package / name).mkdir(parents=True)
        (self.package / "Rattle.json").write_text(MANIFEST, encoding="utf-8")
        (self.package / "benches" / "slow.rt").write_text("fn main() {}\n", encoding="utf-8")
        example = "/// ```\n/// assert!(true);\n/// ```\npub fn f%d() {}\n"
        (self.package / "src" / "lib.rt").write_text("".join(example % i for i in range(3)), encoding="utf-8")

    def pids(self):
        text = self.started.read_text(encoding="utf-8") if self.started.is_file() else ""
        return [int(line) for line in text.splitlines(keepends=True) if line.endswith("\n")]

    def interrupted(self, *argv):
        """Runs the command, sends Ctrl+C when the compiler works, and returns what the command said last."""
        env = dict(os.environ, RATTLE_COMPILER=str(self.compiler), HOME=str(self.tmp))
        # A shell starts what it runs in the background (`&`) with SIGINT ignored, and a child would keep that.
        run = subprocess.Popen([sys.executable, str(SCRIPT), *argv], cwd=self.package, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
                               preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        self.addCleanup(run.stdout.close)
        self.addCleanup(run.stderr.close)
        try:
            end = time.monotonic() + 60
            while not self.pids():
                self.assertIsNone(run.poll(), "it ended before it started the compiler")
                self.assertLess(time.monotonic(), end, "the compiler was not started")
                time.sleep(0.02)
            os.killpg(run.pid, signal.SIGINT)
            _, said = run.communicate(timeout=30)
        finally:
            if run.poll() is None:
                run.kill()
            for pid in self.pids():
                self.addCleanup(self.kill, pid)
        self.assertNotIn("Traceback", said)
        self.assertEqual((run.returncode, said.splitlines()[-1:]), (130, ["interrupted"]))
        self.assertEqual([pid for pid in self.pids() if runs(pid)], [])

    @staticmethod
    def kill(pid):
        if runs(pid):
            os.kill(pid, signal.SIGKILL)

    def test_doctor_stops_its_trial_build(self):
        self.interrupted("doctor")

    def test_bench_says_one_word(self):
        self.interrupted("bench")

    def test_the_time_limit_of_an_example_holds_when_its_child_goes_on(self):
        start = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            cargo_rattle._DocProcesses().run(["/bin/sh", "-c", "sleep 20 & sleep 20"], 0.5)
        self.assertLess(time.monotonic() - start, 10)

    def test_doc_tests_that_wait_do_not_run(self):
        self.interrupted("test", "--doc", "--jobs", "1")


if __name__ == "__main__":
    unittest.main()
