#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of step_memory.py: python3 -B tools/ci/test_step_memory.py"""
import contextlib
import io
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import step_memory  # noqa: E402

OUT = "bazel-out/k8-fastbuild/bin/tests/dialect/moves/moves.theorem"
# As Bazel 9.3.1 prints it for //tests/dialect/moves:moves with the rules on main, with the lines that aren't read
# cut: the theorem reserves 3520, the 80 % of the figure 4400 the rules measured for it, and the verdict 4000 of 5000.
AQUERY = f"""action 'Checking the theorem of //tests/dialect/moves:moves'
  Mnemonic: RattleTheorem
  Target: //tests/dialect/moves:moves
  Configuration: k8-fastbuild
  Execution platform: @@platforms//host:host
  Outputs: [{OUT}, {OUT}.cache]
  ExecutionInfo: {{cpu:1: , resources:memory:3520: }}

action 'Checking the verdict of //tests/dialect/moves:moves'
  Mnemonic: RattleVerdict
  Target: //tests/dialect/moves:moves
  Outputs: [{OUT.replace("theorem", "verdict")}]
  ExecutionInfo: {{cpu:1: , resources:memory:4000: }}
"""

# The same theorem with a reservation of 1 MB, so the figure grown back from it is 1 MB and any step that runs is
# above it: this is what main() measures a started step against when the test wants the run to fail.
AQUERY_TINY = f"""action 'Checking the theorem of //tests/dialect/moves:moves'
  Mnemonic: RattleTheorem
  Target: //tests/dialect/moves:moves
  Outputs: [{OUT}, {OUT}.cache]
  ExecutionInfo: {{cpu:1: , resources:memory:1: }}
"""


class Reading(unittest.TestCase):
    def test_a_step_is_known_by_its_command_line(self):
        words = ["bazel-out/k8-fastbuild/bin/rattle", "theorem", "--crate-name", "moves", "--output", OUT, "src/main.rs", ""]
        self.assertEqual(step_memory.step_of(words), ("theorem", OUT))
        self.assertEqual(step_memory.step_of(["bash", "bazel/step_cache.sh"] + words), ("theorem", OUT))

    def test_another_command_is_no_step(self):
        for words in [["grep", "theorem", "--output", "x"], ["bin/rattle", "object", "--output", "x"], ["bin/rattle", "theorem"], [""],
                      ["bin/rattle", "theorem", "--output"]]:
            self.assertIsNone(step_memory.step_of(words), words)

    def test_the_peak_is_in_megabytes(self):
        # Bazel counts memory in units of 1024 * 1024 bytes and VmHWM is in kB, so 1048576 kB is 1024 of them.
        self.assertAlmostEqual(step_memory.peak_of("Name:\trattle\nVmHWM:\t 1048576 kB\nVmRSS:\t 5 kB\n"), 1024.0)
        self.assertEqual(step_memory.peak_of("Name:\trattle\nState:\tZ (zombie)\n"), 0)

    def test_the_reservations_of_each_output(self):
        found = step_memory.reservations(AQUERY)
        self.assertEqual(found[OUT], ("//tests/dialect/moves:moves", 3520))
        self.assertEqual(found[OUT.replace("theorem", "verdict")], ("//tests/dialect/moves:moves", 4000))


class Judging(unittest.TestCase):
    def setUp(self):
        self.reserved = step_memory.reservations(AQUERY)

    def test_a_step_within_its_figure_passes(self):
        # The rules reserve 80 % of the figure, so a step may take more than it reserves and still be within the
        # figure 4400 the rules measured for this theorem: 4000 MB is no fault.
        lines, wrong = step_memory.report({("theorem", OUT): 4000}, self.reserved)
        self.assertEqual(wrong, 0, lines)

    def test_a_step_above_its_figure_is_named_with_the_figure_to_set(self):
        # The reservation is grown back to the figure 4400 (3520 is its 80 %); a step above it is a fault, and the
        # remedy is the reservation four fifths of the peak, so the figure grown back from it is the peak and the
        # same step passes afterwards.
        lines, wrong = step_memory.report({("theorem", OUT): 4500}, self.reserved)
        self.assertEqual(wrong, 1)
        self.assertIn("//tests/dialect/moves:moves: its theorem took 4500 MB, above the 4400 MB figure the rules "
                      "measured for it (it reserves 3520). Set proof_megabytes = 3600.", "\n".join(lines))

    def test_a_library_step_is_read_at_its_135_percent(self):
        # The library's theorem reserves 135 % of its figure, so the figure is the reservation grown back by 135,
        # not 80: a reservation of 4050 is the figure 3000, and a step of 3000 MB is within it while 3100 is above.
        reserved = {"lib.theorem": ("//library/core:core", 4050)}
        lines, wrong = step_memory.report({("theorem", "lib.theorem"): 3000}, reserved)
        self.assertEqual(wrong, 0, lines)
        lines, wrong = step_memory.report({("theorem", "lib.theorem"): 3100}, reserved)
        self.assertEqual(wrong, 1)
        self.assertIn("above the 3000 MB figure", "\n".join(lines))

    def test_the_same_peak_passes_with_the_suggested_reservation(self):
        # The rule takes max(old, proof_megabytes). 7500 for core used to leave 10665 untouched.
        # Even 3000 for 2222.125 MB would still give a figure of only 2222 MB.
        for target, kind, old, peak, expected in (
            ("//library/core:core", "theorem", 10665, 9287, 12600),
            ("//library/alloc:alloc", "contracts", 1620, 1300, 1800),
            ("//library/alloc:alloc", "typing", 1080, 1000, 1400),
            ("//library/alloc:alloc.tests", "theorem", 2700, 2222.125, 3100),
            ("//library/core:core", "verdict", 4000, 5100, 4100),
            ("//tests/dialect/moves:moves", "theorem", 3520, 4500, 3600),
        ):
            with self.subTest(target=target, kind=kind, peak=peak):
                peaks = {(kind, OUT): peak}
                lines, wrong = step_memory.report(peaks, {OUT: (target, old)})
                self.assertEqual(wrong, 1, lines)
                self.assertIn(f"took {peak} MB", "\n".join(lines))
                match = re.search(r"proof_megabytes = (\d+)", "\n".join(lines))
                self.assertIsNotNone(match, lines)
                suggested = int(match[1])
                self.assertEqual(suggested, expected)
                again, wrong = step_memory.report(peaks, {OUT: (target, max(old, suggested))})
                self.assertEqual(wrong, 0, again)

    def test_a_library_step_that_is_not_one_of_the_three_is_read_at_80(self):
        # The library's verdict is not in proofs.bzl's _LARGE_MEGABYTES, so it reserves 80 % like every other.
        reserved = {"lib.verdict": ("//library/core:core", 4000)}
        lines, wrong = step_memory.report({("verdict", "lib.verdict"): 5000}, reserved)
        self.assertEqual(wrong, 0, lines)  # figure 5000, the step is within it
        lines, wrong = step_memory.report({("verdict", "lib.verdict"): 5100}, reserved)
        self.assertEqual(wrong, 1)

    def test_the_remedy_of_a_contracts_step_names_proofs_bzl(self):
        # proof_megabytes does not reach a contracts or typing step of a large crate, so the remedy says so instead
        # of sending its reader back to the same failure.
        reserved = {"c.out": ("//library/big:big", 6000)}
        lines, wrong = step_memory.report({("contracts", "c.out"): 8000}, reserved)
        self.assertEqual(wrong, 1)
        self.assertIn("a large crate's contracts takes its figure from proofs.bzl", "\n".join(lines))

    def test_a_step_that_no_reservation_is_known_of_does_not_pass(self):
        lines, wrong = step_memory.report({("theorem", "elsewhere"): 1}, self.reserved)
        self.assertEqual(wrong, 1, lines)


@unittest.skipUnless(os.name == "posix", "the paths are Linux's")
class Watching(unittest.TestCase):
    """On a made-up /proc."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.proc, self.base = self.folder.name + "/proc", os.path.realpath(self.folder.name) + "/base"
        os.makedirs(self.base + "/execroot")
        os.makedirs(self.proc + "/self")

    def process(self, pid, words, kilobytes, cwd=None):
        folder = f"{self.proc}/{pid}"
        os.makedirs(folder, exist_ok=True)
        with open(folder + "/cmdline", "w") as f:
            f.write("\0".join(words) + "\0")
        with open(folder + "/status", "w") as f:
            f.write(f"VmHWM:\t{kilobytes} kB\n")
        if not os.path.lexists(folder + "/cwd"):
            os.symlink(cwd or self.base + "/execroot", folder + "/cwd")

    def test_the_highest_value_of_a_step_is_kept(self):
        watch, words = step_memory.Watch(self.base, self.proc), ["bin/rattle", "theorem", "--output", OUT]
        self.process(7, ["bash"], 1)
        watch.look()
        self.assertEqual(watch.peaks, {})
        self.process(7, words, 2_097_152)
        watch.look()
        self.process(7, words, 1_048_576)
        watch.look()
        self.assertEqual(watch.peaks, {("theorem", OUT): 2048.0})

    def test_a_step_of_another_bazel_is_not_ours(self):
        watch = step_memory.Watch(self.base, self.proc)
        self.process(8, ["bin/rattle", "theorem", "--output", OUT], 5, cwd=self.folder.name)
        watch.look()
        self.assertEqual(watch.peaks, {})


@unittest.skipUnless(sys.platform.startswith("linux"), "main() reads /proc and needs Linux")
class Running(unittest.TestCase):
    """main() with a stand-in for bazel: the exit status follows the build, the report's words come out, and a step
    the build starts is measured like a real one."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = os.path.realpath(self.folder.name)
        self.base = self.root + "/base"
        os.makedirs(self.base + "/execroot")
        self.code = self.root + "/code"
        # A stand-in for the compiler: a process whose command line looks like a theorem step, so the watcher reads
        # it. It lives long enough for the watcher to read its peak, and its peak is far above any tiny figure.
        with open(self.base + "/rattle", "w") as f:
            f.write("#!/usr/bin/env python3\nimport time\ntime.sleep(0.4)\n")
        os.chmod(self.base + "/rattle", 0o755)
        with open(self.root + "/bazel", "w") as f:
            f.write(f"""#!/bin/sh
case "$1" in
  info) echo {self.base} ;;
  build)
    if [ -f {self.root}/step ]; then
      cd {self.base}/execroot
      {self.base}/rattle theorem --output {OUT}
    fi
    exit $(cat {self.code})
    ;;
  aquery) cat {self.root}/aquery.txt ;;
esac
""")
        os.chmod(self.root + "/bazel", 0o755)
        with open(self.root + "/aquery.txt", "w") as f:
            f.write(AQUERY)
        with open(self.code, "w") as f:
            f.write("0")

    def run_main(self):
        old = sys.argv
        sys.argv = ["step_memory.py", "--bazel", self.root + "/bazel", "//tests/dialect/moves:moves"]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                step_memory.main()
        except SystemExit as exit_:
            return exit_.code
        finally:
            sys.argv = old
        return 0

    def test_a_build_that_passes_with_no_step_exits_zero(self):
        self.assertEqual(self.run_main(), 0)

    def test_a_build_that_fails_fails_the_run(self):
        with open(self.code, "w") as f:
            f.write("3")
        self.assertEqual(self.run_main(), 3)

    def test_a_step_above_its_figure_makes_the_run_fail(self):
        # The build starts a process whose command line looks like a theorem step; with the reservation of 1 MB the
        # figure is 1 MB and the step is above it, so the run exits 1 even though the build itself passed. This is
        # the case that a `1 if wrong` made `0`, or a watcher that never looks, would let pass.
        with open(self.root + "/aquery.txt", "w") as f:
            f.write(AQUERY_TINY)
        with open(self.root + "/step", "w") as f:
            f.write("")
        self.assertEqual(self.run_main(), 1)

    def test_a_step_within_its_figure_does_not_make_the_run_fail(self):
        # The same started step, against the real reservation: its figure is 4400 MB and the step is within it, so
        # the run exits with the build's status (0), not 1.
        with open(self.root + "/step", "w") as f:
            f.write("")
        self.assertEqual(self.run_main(), 0)


if __name__ == "__main__":
    unittest.main()
