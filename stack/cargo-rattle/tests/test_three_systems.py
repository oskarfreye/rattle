# Copyright 2026 Rattle Foundation contributors
# SPDX-License-Identifier: Apache-2.0

"""What differs between Linux, Windows and a Mac where the Mac's changes and those of `main` meet: a compiler
package has `std/` or `library/`, and `prove` runs on Linux and on Windows. The systems are the script's own
globals, set for the test, so these run everywhere.

Run: python3 -m unittest discover -s tests -p 'test_three_systems.py' -v
"""

import contextlib
import io
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import _cwd, cargo_rattle as m, run_cargo_rattle
from test_toolchain import deny_access


SYSTEMS = ("Linux", "Windows", "macOS")


def on(system):
    """The script as it is on SYSTEM: Linux and Windows on x86-64, and a Mac."""
    return mock.patch.multiple(m, IS_MAC=system == "macOS", IS_WINDOWS=system == "Windows", LINUX_MACHINE="x86_64")


def stand_in(folder):
    """A package with the files that the script looks for on this system, and a compiler that is never started."""
    std = folder / m._std_name()
    for name in ("core", "alloc", "std"):
        marker = m._std_marker(std, name)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_bytes(b"")
    exe = folder / m.compiler_names()[0]
    exe.write_bytes(b"")
    exe.chmod(0o755)
    return folder


@contextlib.contextmanager
def arm64_linux():
    with mock.patch.multiple(m, IS_MAC=False, IS_WINDOWS=False, LINUX_MACHINE="aarch64"):
        yield


@mock.patch.dict(os.environ, RATTLE_STD="", RATTLE_COMPILER="")
class Systems(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def compiler(self, folder):
        return m._compiler_in(stand_in(self.tmp / folder))

    def test_a_library_folder_that_is_shut_is_named_and_not_called_absent(self):
        for system, name in (("Linux", "std"), ("macOS", "library")):
            with self.subTest(system=system), on(system):
                folder = stand_in(self.tmp / system)
                with deny_access(folder / name):
                    for said in (m._compiler_problem(folder), m._named_problem(folder)):
                        self.assertEqual(said, "`%s` cannot be searched, so what it holds cannot be read" % (folder / name))

    def test_a_program_that_needs_an_image_gets_none_for_another_system_than_linux(self):
        """None, and not False: who calls it asks for `is None`, and would hand False on as the C compiler."""
        for system in ("Windows", "macOS"):
            with self.subTest(system=system), on(system), contextlib.redirect_stderr(io.StringIO()) as err:
                job = types.SimpleNamespace(compiler=self.compiler(system), quiet=True)
                with mock.patch.object(m, "find_c_compiler", side_effect=AssertionError("it looked for a C compiler")):
                    self.assertIsNone(m.Build.image_compiler(job, "app", "getpid"))
                self.assertIn("makes none for %s yet" % system, err.getvalue())

    def test_the_list_of_commands_says_what_prove_and_antt_lsp_are_for(self):
        self.assertIn("prove            prove the package for x86_64-linux with", m.__doc__)
        self.assertRegex(m.__doc__, r"(?m)^  cargo rattle antt-lsp .*\(Linux only\)$")

    def test_test_without_a_crate_or_a_module_asks_for_a_module(self):
        with tempfile.TemporaryDirectory() as folder, _cwd(Path(folder)):
            Path("Rattle.json").write_text("{}")
            for system in SYSTEMS:
                with self.subTest(system=system), on(system):
                    code, _, err = run_cargo_rattle("test")
                    self.assertEqual(code, 1)
                    if system != "macOS":  # its words are its own
                        self.assertIn("no MODULE.bazel in", err)
                    self.assertNotIn("Nothing runs the `#[test]` functions", err)  # `test` does, in a package

    def test_watch_starts_no_proof_on_a_mac_and_does_on_windows(self):
        for system in SYSTEMS:
            with self.subTest(system=system), on(system), mock.patch.object(m, "_Phase") as phase, mock.patch.object(m.threading, "Thread"):
                watch = mock.MagicMock(prove_at=1.0, clock=lambda: 2.0, phases={})
                m.Watch.tick(watch)
                self.assertEqual(phase.called, system != "macOS")
                self.assertIsNone(watch.prove_at)

    def test_doctor_tries_a_proof_where_prove_runs(self):
        steps = []

        def step(args, *_):
            steps.append(args[0])
            return 0, "", "42", 3

        for system, kit, trial in (("Linux", True, "ok"), ("Windows", True, "ok"), ("Windows", False, "skip"), ("macOS", True, "skip"),
                                   ("ARM64 Linux", True, "warning")):
            steps.clear()
            with self.subTest(system=system, kit=kit), arm64_linux() if system == "ARM64 Linux" else on(system), \
                    mock.patch.object(m, "_tables_in_memory", return_value=None), mock.patch.object(m, "_doctor_step", step):
                compiler = self.compiler("%s %s" % (system, kit))
                if kit:
                    (compiler.exe.parent / "prove").mkdir()
                got = m._doctor_trial(compiler)[1]
                self.assertEqual((got[0], "prove" in steps), (trial, trial == "ok"), got)


if __name__ == "__main__":
    unittest.main()
