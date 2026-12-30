# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `cargo rattle` on a Mac: the compiler package is `rattle-aarch64-macos`, a build is told
`--target arm64-macos`, nothing is proved there and `prove` and `doctor` say so, and a build never fails for want of a
proof. They run on any system: the Mac is the module's own globals, set for the test.

Run: python3 -m unittest discover -s tests -p 'test_macos.py' -v
"""

import os
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from test_cargo_rattle import _cwd, cargo_rattle as m, run_cargo_rattle


def _compiler(tmp, target="arm64-macos"):
    exe = Path(tmp) / "rattle"
    exe.write_bytes(b"#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)
    std = Path(tmp) / "library"
    for name in ("core", "alloc", "std", "os", "access", "heap", "global"):
        (std / name / "src").mkdir(parents=True)
        (std / name / "src" / "lib.rt").write_text("", encoding="utf-8")
    with mock.patch.object(m, "compiler_names", lambda: ("rattle", "rattle-aarch64-macos", target)):
        return m.Compiler(exe, std)


def on_a_mac():
    return mock.patch.multiple(m, IS_MAC=True, IS_WINDOWS=False)


@mock.patch.dict(os.environ, RATTLE_STD="")
class MacTests(unittest.TestCase):
    def test_a_change_below_the_mac_library_root_rebuilds_the_program(self):
        built = []

        def run(job, command, *rest, **keywords):
            built.append(module.read_bytes())
            Path(command[command.index("--output") + 1]).write_bytes(built[-1])
            return 0, "", ""

        with tempfile.TemporaryDirectory() as tmp, on_a_mac(), _cwd(Path(tmp)):
            package = Path(tmp) / "package"
            package.mkdir()
            compiler = _compiler(package)
            root = compiler.std / "std" / "src"
            (root / "lib.rt").write_text("pub mod env;\n", encoding="utf-8")
            module = root / "env.rt"
            old, new = b"pub const K: u8 = 1;\n", b"pub const K: u8 = 2;\n"
            module.write_bytes(old)
            code, out, err = run_cargo_rattle("new", "hello")
            self.assertEqual(code, 0, out + err)
            with _cwd(Path(tmp) / "hello"), mock.patch.object(m.Build, "run", run):
                def build_twice():
                    for _ in range(2):
                        code, out, err = run_cargo_rattle("build", "--compiler", str(package))
                        self.assertEqual(code, 0, out + err)

                build_twice()
                self.assertEqual(built, [old])
                was = module.stat()
                module.write_bytes(new)
                os.utime(module, ns=(was.st_atime_ns, was.st_mtime_ns))
                build_twice()
                self.assertEqual(built, [old, new])

    def test_no_note_sends_a_system_without_proofs_to_a_proof(self):
        left_out = [("skip", "Trial build", "left out (--quick)", None)]
        for mac, windows in ((True, False), (False, True), (False, False)):
            with self.subTest(mac=mac, windows=windows), mock.patch.multiple(m, IS_MAC=mac, IS_WINDOWS=windows, LINUX_MACHINE="x86_64"):
                proves = not mac
                self.assertIn("run `cargo rattle prove`;" if proves else "run `cargo rattle prove`, not on this system yet;", m._plain_dialect_note())
                self.assertIn("`cargo rattle prove` asks" if proves else "`cargo rattle prove`, not on this system yet, asks", m.exit_hint(-8))
                says = "a new package builds, runs and is proved." if proves else "a new package builds and runs."
                self.assertTrue(m._doctor_text(left_out).endswith(says), m._doctor_text(left_out))
        self.assertEqual(m.PLAIN_DIALECT_NOTE, m._plain_dialect_note())
        self.assertIn("and proves it where `prove` runs.", " ".join(run_cargo_rattle("doctor", "--help")[1].split()))

    def test_a_folder_that_is_no_compiler_package_is_told_what_a_mac_package_has(self):
        root = "library/std/src/lib.rt"
        with tempfile.TemporaryDirectory() as tmp, on_a_mac():
            folder = Path(tmp).resolve() / "package"
            (folder / "std").mkdir(parents=True)
            (folder / "std" / "std.rti").write_bytes(b"")  # what a Linux package has does not count here
            for add, lacks in ((None, "it has no `rattle` and no `%s`" % root), ("rattle", "it has no `%s`" % root)):
                if add:
                    (folder / add).write_bytes(b"")
                    (folder / add).chmod(0o755)
                with self.subTest(lacks=lacks):
                    self.assertEqual(m._named_problem(folder), lacks)
                    self.assertEqual(m._compiler_problem(folder), lacks)
                    self.assertIsNone(m._compiler_in(folder))
            with mock.patch.dict(os.environ, RATTLE_STD=str(folder / "std")):
                self.assertEqual(m._named_problem(folder), "$RATTLE_STD names %s, which has no `std/src/lib.rt`" % (folder / "std"))
            (folder / root).parent.mkdir(parents=True)
            (folder / root).write_bytes(b"")
            self.assertIsNone(m._compiler_problem(folder))
            self.assertEqual(m._compiler_in(folder).system, "macOS")

    @unittest.skipIf(os.name == "nt", "a file's time of change is that of its creation there: see test_compiler_identity")
    def test_the_sums_of_an_old_mac_compiler_are_kept(self):
        """`std/*.rti` are the files of the other packages; without one the sums would be made again at each step."""
        hashed = []
        real = m._hash_file
        with tempfile.TemporaryDirectory() as tmp, on_a_mac(), mock.patch.object(m, "_COMPILER_FACTS_AGE_NS", -10**9), \
                mock.patch.object(Path, "home", return_value=Path(tmp) / "home"), \
                mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "", "CARGO_RATTLE_HOME": ""}), \
                mock.patch.object(m, "_hash_file", lambda p: hashed.append(Path(p).name) or real(p)):
            package = Path(tmp) / "package"
            package.mkdir()
            compiler = _compiler(package)
            m._compiler_facts_memory.clear()
            self.addCleanup(m._compiler_facts_memory.clear)
            first = compiler.identity()
            self.assertEqual(hashed, ["rattle", "lib.rt"])
            self.assertEqual(compiler.identity(), first)
            self.assertEqual(hashed, ["rattle", "lib.rt"])

    def test_the_package_names_a_mac_and_the_target_is_arm64_macos(self):
        with on_a_mac():
            self.assertEqual(m.compiler_names(), ("rattle", "rattle-aarch64-macos", "arm64-macos"))
        self.assertEqual(m.MACOS_PACKAGE, "rattle-aarch64-macos.tar.gz")

    def test_a_text_names_the_folders_that_the_package_of_this_system_has(self):
        """The Mac package has `library/`, the library's sources, and no `std/`."""
        asks = [("build",), ("try",), ("test",), ("bench",), ("status",), ("fuzz", "run"), ("fuzz", "tmin"),
                ("toolchain", "install"), ("toolchain", "link")]
        for mac, folder, other in ((True, "library", "std"), (False, "std", "library")):
            for words in asks:
                with self.subTest(mac=mac, words=words), mock.patch.multiple(m, IS_MAC=mac, IS_WINDOWS=False, LINUX_MACHINE="x86_64"):
                    code, out, err = run_cargo_rattle(*words, "--help")
                    self.assertEqual(code, 0, out + err)
                    text = " ".join(out.split())
                    self.assertIn("`rattle` and `%s/`" % folder, text)
                    self.assertNotIn("`%s/`" % other, text)

    def test_a_refusal_for_want_of_a_compiler_names_the_folders_of_this_system(self):
        crates = [("app", Path("src/lib.rt"), [])]
        for mac, folder in ((True, "library"), (False, "std")):
            with self.subTest(mac=mac), mock.patch.multiple(
                    m, IS_MAC=mac, IS_WINDOWS=False, LINUX_MACHINE="x86_64", find_compiler=lambda chosen: None, doc_crates=lambda package: crates):
                with self.assertRaises(SystemExit) as stop:
                    m._fuzz_build("app", "parse", Path("fuzz/parse.rt"), mock.Mock(compiler=None))
                self.assertIn("a compiler package (`rattle` and `%s/`) with --compiler" % folder, str(stop.exception))

    def test_doc_tests_and_benchmarks_without_a_compiler_name_the_folders_of_this_system(self):
        with tempfile.TemporaryDirectory() as tmp, _cwd(Path(tmp)):
            code, out, err = run_cargo_rattle("new", "--lib", "hello")
            self.assertEqual(code, 0, out + err)
            package = Path(tmp) / "hello"
            (package / "src" / "lib.rt").write_text("/// ```\n/// assert!(true);\n/// ```\npub fn one() -> u8 { 1 }\n",
                                                    encoding="utf-8")
            (package / "benches").mkdir()
            (package / "benches" / "speed.rt").write_text("fn main() {}\n", encoding="utf-8")
            with _cwd(package):
                for mac, folder in ((True, "library"), (False, "std")):
                    for words, says in ((("test", "--doc"), "no compiler to run them"), (("bench",), "no compiler to build them")):
                        with self.subTest(mac=mac, words=words), mock.patch.multiple(
                                m, IS_MAC=mac, IS_WINDOWS=False, LINUX_MACHINE="x86_64", find_compiler=lambda chosen: None):
                            code, out, err = run_cargo_rattle(*words)
                            self.assertNotEqual(code, 0, out + err)
                            self.assertIn("%s: name a compiler package (`rattle` and `%s/`) with --compiler" % (says, folder), err)

    def test_a_compiler_for_the_mac_is_foreign_and_not_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _compiler(tmp)
            self.assertTrue(compiler.foreign)
            self.assertFalse(compiler.windows)
            self.assertEqual(compiler.system, "macOS")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(_compiler(tmp, "x86_64-linux").foreign)

    def test_the_target_is_passed_for_a_mac_and_not_for_linux(self):
        for target, flags in (("arm64-macos", ["--target", "arm64-macos"]), ("x86_64-linux", [])):
            with tempfile.TemporaryDirectory() as tmp:
                job = mock.Mock()
                job.compiler = _compiler(tmp, target)
                owner = next(c for c in vars(m).values() if isinstance(c, type) and "target_flags" in vars(c))
                self.assertEqual(owner.target_flags(job), flags)

    def test_the_library_of_a_mac_is_its_sources(self):
        with tempfile.TemporaryDirectory() as tmp, on_a_mac():
            compiler = _compiler(tmp)
            self.assertEqual(compiler.libraries(), list(m._DOC_LIBRARIES))
            words = m._library_words(compiler.std, compiler.libraries(), Path(tmp))
            self.assertEqual([w.split("=")[0] for w in words], ["core", "os", "global", "access", "alloc", "heap", "std"])
            self.assertTrue(words[0].endswith("library/core/src/lib.rt") or words[0].endswith("library\\core\\src\\lib.rt"))
            self.assertEqual(words[-1].split(",")[1:], ["core", "os", "access", "heap", "global", "alloc"])
            self.assertEqual(m._std_name(), "library")

    def test_a_package_for_the_mac_is_found_by_its_library_folder(self):
        with tempfile.TemporaryDirectory() as tmp, on_a_mac():
            _compiler(tmp)
            self.assertIsNotNone(m._compiler_in(Path(tmp)))
            self.assertIsNone(m._compiler_problem(Path(tmp)))
            self.assertIsNone(m._compiler_in(Path(tmp) / "nowhere"))

    def test_what_needs_the_steps_one_by_one_says_so_on_a_mac(self):
        with tempfile.TemporaryDirectory() as tmp, on_a_mac():
            compiler = _compiler(tmp)
            with self.assertRaises(SystemExit):
                m.refuse_on_mac(compiler, "`cargo rattle check`")
        with tempfile.TemporaryDirectory() as tmp:
            m.refuse_on_mac(_compiler(tmp, "x86_64-linux"), "`cargo rattle check`")

    def test_a_build_on_a_mac_is_one_command_for_the_whole_program_and_says_not_proved(self):
        seen = []

        def run(job, command, *rest, **keywords):
            seen.append(command)
            out = command[command.index("--output") + 1]
            Path(out if Path(out).is_absolute() else Path.cwd() / out).write_bytes(b"x")
            return 0, "", "note: this build checks no proof\n"

        with tempfile.TemporaryDirectory() as tmp, on_a_mac():
            package = Path(tmp) / "package"
            package.mkdir()
            _compiler(package)
            with mock.patch.object(m, "compiler_names", lambda: ("rattle", "rattle-aarch64-macos", "arm64-macos")), \
                    mock.patch.object(m.Build, "run", run), _cwd(Path(tmp)):
                code, out, err = run_cargo_rattle("new", "hello")
                self.assertEqual(code, 0, out + err)
                with _cwd(Path(tmp) / "hello"):
                    code, out, err = run_cargo_rattle("build", "--compiler", str(package))
            self.assertEqual(code, 0, out + err)
        self.assertEqual(len(seen), 1)
        command = seen[0]
        self.assertEqual(command[1:3], ["build", "--unproved"])
        self.assertEqual(command[command.index("--target") + 1], "arm64-macos")
        self.assertNotIn("--baseline", command)
        self.assertEqual([w for w in command if w.startswith("std=")][0].count(","), 6)
        self.assertFalse(any(w.endswith(".rti") for w in command))
        self.assertIn("nothing was proved", err + out)

    def test_a_mac_has_no_proofs_and_prove_says_where(self):
        with on_a_mac(), self.assertRaises(SystemExit) as raised:
            m.Prove(mock.Mock())
        self.assertIn("Linux and Windows only", str(raised.exception))
        self.assertIn("macOS", str(raised.exception))

    def test_doctor_has_no_kit_and_says_that_nothing_on_a_mac_is_proved(self):
        with on_a_mac():
            status, label, detail, fix = m._doctor_check_prove_kit(None)
        self.assertEqual((status, label), ("skip", "Proof kit"))
        self.assertIn("nothing", fix)
        self.assertNotIn("wsl", fix)

    def test_doctor_names_the_mac_package_when_there_is_no_compiler(self):
        with mock.patch.object(m._platform, "system", lambda: "Darwin"):
            status, label, detail, fix = m._doctor_check_compiler(None)
        self.assertEqual(status, "error")
        self.assertIn("rattle-aarch64-macos.tar.gz", fix)

    def test_the_note_says_on_a_mac_where_proofs_run(self):
        with on_a_mac():
            self.assertIn("on Linux and Windows only", m.not_checked_note())


if __name__ == "__main__":
    unittest.main()
