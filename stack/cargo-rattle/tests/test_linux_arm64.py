# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""`cargo rattle` on ARM64 Linux: programs are built for the machine, and `prove` stays with x86_64-linux."""

import argparse
import io
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import _cwd, cargo_rattle as m, run_cargo_rattle
from test_prove import ProveBase
from test_toolchain import deny_access


@mock.patch.dict(os.environ, RATTLE_STD="")
@mock.patch.multiple(m, IS_WINDOWS=False, IS_MAC=False)
@mock.patch.object(m, "LINUX_MACHINE", "aarch64", create=True)
class LinuxArm64Tests(unittest.TestCase):
    def test_host_selects_a_linux_package_of_its_own(self):
        for machine in ("aarch64", "arm64", "x86_64"):
            with self.subTest(machine=machine), mock.patch.object(m, "LINUX_MACHINE", machine):
                target = "x86_64-linux" if machine == "x86_64" else "aarch64-linux"
                self.assertEqual(m.compiler_names(), ("rattle", "rattle-" + target, target))

    def test_build_reads_the_sources_and_rebuilds_after_a_library_edit(self):
        commands = []

        def compile_program(job, command, *args, **kwargs):
            commands.append(command)
            Path(command[command.index("--output") + 1]).write_bytes(b"program")
            return 0, "", ""

        with tempfile.TemporaryDirectory() as tmp, _cwd(Path(tmp)):
            package = Path(tmp) / "compiler"
            package.mkdir()
            (package / "rattle").write_bytes(b"")
            for name in ("core", "os", "access", "global", "alloc", "heap", "std"):
                src = package / "library" / name / "src"
                src.mkdir(parents=True)
                (src / "lib.rt").write_text("", encoding="utf-8")
            module = src / "env.rt"
            module.write_text("pub const K: u8 = 1;", encoding="utf-8")
            code, out, err = run_cargo_rattle("new", "hello")
            self.assertEqual(code, 0, out + err)
            with _cwd(Path(tmp) / "hello"), mock.patch.object(m.Build, "run", compile_program):
                for n in (1, 1, 2):
                    if n == 2:
                        module.write_text("pub const K: u8 = 2;", encoding="utf-8")
                    code, out, err = run_cargo_rattle("build", "--compiler", str(package))
                    self.assertEqual(code, 0, out + err)
            self.assertEqual(len(commands), 2)
            for command in commands:
                self.assertEqual(command[1:3], ["build", "--unproved"])
                self.assertEqual(command[command.index("--target") + 1], "aarch64-linux")
                self.assertNotIn("--baseline", command)
                self.assertEqual(len([v for v in command if "/src/lib.rt" in v.replace('\\', "/")]), 7)
                self.assertFalse(any(v.endswith(".rti") for v in command))
            self.assertIn("nothing was proved", out + err)

    def test_a_release_build_optimizes_the_whole_program_and_a_dev_build_does_not(self):
        levels = []

        def compile_program(job, command, *args, **kwargs):
            levels.append([word for word in command if word in ("-O3", "--whole-program")])
            Path(command[command.index("--output") + 1]).write_bytes(b"program")
            return 0, "", ""

        with tempfile.TemporaryDirectory() as tmp, _cwd(Path(tmp)):
            package = Path(tmp) / "compiler"
            (package / "library/std/src").mkdir(parents=True)
            for name in ("rattle", "library/std/src/lib.rt"):
                (package / name).write_bytes(b"")
            run_cargo_rattle("new", "hello")
            with _cwd(Path(tmp) / "hello"), mock.patch.object(m.Build, "run", compile_program):
                for options in ((), ("--release",)):
                    code, out, err = run_cargo_rattle("build", *options, "--compiler", str(package))
                    self.assertEqual(code, 0, out + err)
        self.assertEqual(levels, [[], ["-O3", "--whole-program"]])

    def test_a_package_with_no_arm_library_is_refused_in_a_clear_sentence(self):
        with tempfile.TemporaryDirectory() as tmp, _cwd(Path(tmp)):
            code, out, err = run_cargo_rattle("new", "hello")
            self.assertEqual(code, 0, out + err)
            (Path(tmp) / "hello" / "benches").mkdir()
            (Path(tmp) / "hello" / "benches" / "one.rt").write_text("fn main() {}\n", encoding="utf-8")
            for kept, x86 in (("std/std.rti", True), ("library/empty", False)):
                package = Path(tmp) / kept.partition("/")[0]
                (package / kept).parent.mkdir(parents=True)
                for name in ("rattle", kept):
                    (package / name).write_bytes(b"")
                for command in ("build", "run", "check", "bench"):
                    with self.subTest(kept=kept, command=command), _cwd(Path(tmp) / "hello"):
                        code, out, err = run_cargo_rattle(command, "--compiler", str(package))
                        self.assertNotEqual(code, 0)
                        self.assertIn("has no standard library for ARM64 Linux", err)
                        self.assertEqual("only `prove` takes that here" in err, x86)

    @unittest.skipIf(os.name == "nt", "no folder there refuses a search by its mode")
    def test_a_folder_that_refuses_is_named_and_ends_in_no_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve() / "package"
            (folder / "library/std/src").mkdir(parents=True)
            for name in ("rattle", "library/std/src/lib.rt"):
                (folder / name).write_bytes(b"")
            self.assertEqual(m._compiler_in(folder).system, "ARM64 Linux")
            os.chmod(folder, stat.S_IRUSR | stat.S_IWUSR)
            try:
                with deny_access(folder):
                    self.assertIsNone(m._compiler_in(folder))
                    for problem in (m._named_problem(folder), m._compiler_problem(folder)):
                        self.assertEqual(problem, "`%s` cannot be searched, so what it holds cannot be read" % folder)
            finally:
                os.chmod(folder, stat.S_IRWXU)

    def test_prove_stays_with_x86_64_linux(self):
        """It takes an x86-64 package as before, whose kit is the next thing it asks for, and no ARM64 one."""
        with tempfile.TemporaryDirectory() as tmp, _cwd(Path(tmp)):
            run_cargo_rattle("new", "hello")
            for library, says in (("std/std.rti", "this compiler package has no proof kit"),
                                  ("library/std/src/lib.rt", "`prove` is for x86_64-linux only")):
                package = Path(tmp) / library.partition("/")[0]
                (package / library).parent.mkdir(parents=True)
                for name in ("rattle", library):
                    (package / name).write_bytes(b"")
                with self.subTest(library=library), _cwd(Path(tmp) / "hello"):
                    code, out, err = run_cargo_rattle("prove", "--compiler", str(package))
                    self.assertNotEqual(code, 0)
                    self.assertIn(says, err)

    def test_a_package_for_the_other_machine_does_not_hide_the_right_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            x86, arm = Path(tmp) / "x86", Path(tmp) / "arm"
            for package, marker in ((x86, "std/std.rti"), (arm, "library/std/src/lib.rt")):
                (package / marker).parent.mkdir(parents=True)
                for name in ("rattle", marker):
                    (package / name).write_bytes(b"")
            with mock.patch.object(m, "active_toolchain", return_value=None), mock.patch.dict(os.environ, RATTLE_COMPILER=""):
                for on_path, folders in ((None, [x86, arm]), (None, [arm, x86]), (x86, [arm]), (arm, [x86])):
                    with self.subTest(on_path=on_path, folders=folders), \
                            mock.patch.object(m, "which_on_path", return_value=on_path and on_path / "rattle"), \
                            mock.patch.object(m, "_package_folders", return_value=folders):
                        self.assertEqual(m.locate_compiler(None).exe.parent.name, "arm")
                        self.assertEqual(m.locate_compiler(None, proves=True).exe.parent.name, "x86")
                for only in (x86, arm):  # the wrong one is better than none: the refusal can say what it is
                    with self.subTest(only=only), mock.patch.object(m, "which_on_path", return_value=None), \
                            mock.patch.object(m, "_package_folders", return_value=[only]):
                        for proves in (False, True):
                            self.assertEqual(m.locate_compiler(None, proves=proves).exe.parent, only)

    def test_what_needs_single_steps_says_so_and_a_program_beside_the_build_is_for_this_machine(self):
        with tempfile.TemporaryDirectory() as tmp, _cwd(Path(tmp)):
            package = Path(tmp) / "compiler"
            (package / "library/std/src").mkdir(parents=True)
            for name in ("rattle", "library/std/src/lib.rt"):
                (package / name).write_bytes(b"")
            command = m.app_command(package, {}, [], Path(tmp) / "one.rt", Path(tmp) / "one")
            self.assertEqual(command[command.index("--target") + 1], "aarch64-linux")
            run_cargo_rattle("new", "both", "--lib")
            (Path(tmp) / "both" / "Cargo.toml").write_text('[package]\nname = "both"\nversion = "0.1.0"\n', encoding="utf-8")
            with _cwd(Path(tmp) / "both"):
                for command, says in (("build", "is unavailable on ARM64 Linux"), ("contracts", "is unavailable on ARM64 Linux"),
                                      ("try", "is unavailable on ARM64 Linux"), ("test", "on ARM64 Linux yet")):
                    with self.subTest(command=command):
                        code, out, err = run_cargo_rattle(command, "--compiler", str(package))
                        self.assertNotEqual(code, 0)
                        self.assertIn(says, err)
            x86 = Path(tmp) / "x86" / "std"
            x86.mkdir(parents=True)
            for name in ("core", "alloc", "std"):
                (x86 / (name + ".rti")).write_bytes(b"")
            status, _, said, _ = m._doctor_check_stdlib(m.Compiler(x86.parent / "rattle", x86))
            self.assertEqual(status, "error")
            self.assertIn("only `prove` takes that here", said)

    def test_doctor_rejects_a_proof_kit_beside_an_arm_compiler(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = m.Compiler(Path(tmp) / "rattle", Path(tmp) / "library")
            self.assertEqual(m._doctor_check_prove_kit(compiler)[0], "warning")
            (Path(tmp) / "prove").mkdir()
            self.assertEqual(m._doctor_check_prove_kit(compiler)[0], "error")


@mock.patch.object(m, "LINUX_MACHINE", "aarch64")
class ProofsOnLinuxArm64(ProveBase):
    """`prove` with a stand-in for the x86-64 compiler and its kit, and the machine's own package found before it."""

    def setUp(self):
        super().setUp()
        arm = self.tmp / "arm"
        (arm / "library/std/src").mkdir(parents=True)
        for name in ("rattle", "library/std/src/lib.rt"):
            (arm / name).write_bytes(b"")
        self.enterContext(mock.patch.object(m, "_package_folders", return_value=[arm, self.compiler]))
        self.app = self.package(self.work / "p", {"app": ("bin", ["std"], {})})

    def test_prove_says_that_the_proof_is_about_the_x86_64_program(self):
        note = "this proof is about the program for x86_64-linux, not the one that `build` makes here"
        for machine, says in (("aarch64", True), ("x86_64", False)):
            with self.subTest(machine=machine), mock.patch.object(m, "LINUX_MACHINE", machine):
                code, out, err = self.prove(self.app)
                self.assertEqual(code, 0, out + err)
                self.assertEqual(note in err, says)

    def test_the_language_server_starts_the_antt_of_the_package_that_proves(self):
        seen = []

        def start(command, **options):
            seen.append(command)
            raise OSError("not here")

        editor = m._ProofEditor(argparse.Namespace(compiler=None), io.BytesIO())
        with _cwd(self.app), mock.patch.object(m.subprocess, "run", start), self.assertRaises(OSError):
            editor.receive({"jsonrpc": "2.0", "method": "initialize", "id": 1, "params": {}})
        self.assertEqual(seen, [[self.compiler / "antt", "lsp"]])

    def test_what_reads_a_proof_takes_the_package_that_made_it(self):
        for words, says in ((("prove",), "Proved `app`"), (("prove", "--check-kit"), "the proof kit in %s" % self.kit),
                            (("status",), "app (program, 1 file): proved\n")):
            with self.subTest(words=words):
                code, out, err = self.run_in(self.app, *words)
                self.assertEqual(code, 0, out + err)
                self.assertIn(says, out + err)
