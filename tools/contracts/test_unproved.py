# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of unproved.py: python3 -B tools/contracts/test_unproved.py"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unproved  # noqa: E402


def make_files(folder: str, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = os.path.join(folder, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)


CORE_BUILD = """\
load("//bazel:rules.bzl", "rattle_library")

rattle_library(
    name = "core",
    unproved = [
        "any-outline-unproved",
        "ptr-unproved",
    ],
)
"""

STD_BUILD = """\
load("//bazel:rules.bzl", "rattle_library")

rattle_library(
    name = "std",
    unproved = [
        "os-unproved",
        "process-launch",
    ],
)
"""

GPU_BUILD = """\
load("//bazel:rules.bzl", "rattle_library")

rattle_library(
    name = "gpu",
    proved = False,
)
"""

SAFE_BUILD = """\
load("//bazel:rules.bzl", "rattle_library")

rattle_library(name = "safe")
"""

FIXTURE_FILES: dict[str, str] = {
    "core/BUILD.bazel": CORE_BUILD,
    "core/src/lib.rt": "pub mod any;\npub mod ptr;\npub fn proved_fn() -> u8 { 1 }\n",
    "core/src/any.rt": "pub mod outline;\n",
    "core/src/any/outline.rt": """\
pub fn outside_inline() -> u8 { 1 }
mod unproved {
    fn inline_helper() -> u8 { 2 }
    pub fn is() -> bool { true }
    #[test]
    fn ignored_test() {}
    #[cfg(test)]
    mod tests {
        fn also_ignored() {}
    }
}
""",
    "core/src/ptr.rt": "mod unproved;\n",
    "core/src/ptr/unproved.rt": """\
// fn in_comment() {}
pub unsafe fn read_volatile() -> u8 {
    let _ = "fn in_string() {}";
    let _fp: fn(u8) -> u8 = helper_target;
    1
}
fn helper_target(x: u8) -> u8 { x }
macro_rules! by_parts {
    ($($read:ident $Part:ty),*) => {$(
        unsafe fn $read() -> $Part { 0 }
    )*};
}
by_parts!(read_u8 u8, read_u16 u16, read_u32 u32);
impl *const u8 {
    pub unsafe fn read_volatile(self) -> u8 { 0 }
}
""",
    "std/BUILD.bazel": STD_BUILD,
    "std/src/lib.rt": "pub mod os;\npub mod process;\n",
    "std/src/os.rt": "pub mod unproved;\n",
    "std/src/os.windows.rt": "pub mod unproved;\n",
    "std/src/os/unproved.rt": "pub unsafe fn fork() -> isize { 0 }\nfn raw_fork() -> isize { 0 }\n",
    "std/src/os/unproved.windows.rt": "pub unsafe fn fork() -> isize { -38 }\n",
    "std/src/process.rt": "pub mod launch;\npub mod command;\n",
    "std/src/process/command.rt": "pub fn new() {}\n",
    "std/src/process/launch.rt": "pub fn spawn() {}\n",
    "gpu/BUILD.bazel": GPU_BUILD,
    "gpu/src/lib.rt": 'extern "C" {\n    fn gpu_intrinsic() -> u32;\n}\npub fn thread_x() -> u32 { 0 }\n',
    "gpu/src/extra.windows.rt": "pub fn win_gpu_helper() -> u32 { 0 }\n",
    "safe/BUILD.bazel": SAFE_BUILD,
    "safe/src/lib.rt": "pub fn completely_proved() -> u8 { 1 }\n",
}


class UnprovedTests(unittest.TestCase):
    def run_cli(self, root: str, lockfile: str, *flags: str) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = unproved.main(["--root", root, "--lockfile", lockfile, *flags])
        return code, buf.getvalue()

    def build_fixture(self) -> tuple[tempfile.TemporaryDirectory[str], str, str]:
        tmp = tempfile.TemporaryDirectory()
        root = os.path.join(tmp.name, "library")
        lockfile = os.path.join(tmp.name, "unproved.txt")
        make_files(root, FIXTURE_FILES)
        actual = unproved.scan_library(root)
        rows = [
            unproved.LockRow(crate=c, region=r, file=f, name=n, count=cnt, reason="existing exception")
            for (c, r, f, n), cnt in sorted(actual.items())
        ]
        unproved.write_text(lockfile, unproved.format_lockfile(rows))
        return tmp, root, lockfile

    def test_discovers_private_inline_macro_windows_and_proved_false(self) -> None:
        tmp, root, lockfile = self.build_fixture()
        try:
            actual = unproved.scan_library(root)
            self.assertEqual(
                actual,
                {
                    ("core", "any-outline-unproved", "any/outline.rt", "inline_helper"): 1,
                    ("core", "any-outline-unproved", "any/outline.rt", "is"): 1,
                    ("core", "ptr-unproved", "ptr/unproved.rt", "$read"): 1,
                    ("core", "ptr-unproved", "ptr/unproved.rt", "helper_target"): 1,
                    ("core", "ptr-unproved", "ptr/unproved.rt", "read_volatile"): 2,
                    ("gpu", "proved = False", "extra.windows.rt", "win_gpu_helper"): 1,
                    ("gpu", "proved = False", "lib.rt", "gpu_intrinsic"): 1,
                    ("gpu", "proved = False", "lib.rt", "thread_x"): 1,
                    ("std", "os-unproved", "os/unproved.rt", "fork"): 1,
                    ("std", "os-unproved", "os/unproved.rt", "raw_fork"): 1,
                    ("std", "os-unproved", "os/unproved.windows.rt", "fork"): 1,
                    ("std", "process-launch", "process/launch.rt", "spawn"): 1,
                },
            )
            code, _ = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 0)
        finally:
            tmp.cleanup()

    def test_growth_with_unchanged_build_file_fails(self) -> None:
        tmp, root, lockfile = self.build_fixture()
        try:
            # Add a private helper inside an existing unproved file without touching BUILD.bazel.
            os_unproved = os.path.join(root, "std/src/os/unproved.rt")
            with open(os_unproved, "a", encoding="utf-8") as f:
                f.write("fn raw_exit_group_at_once() {}\n")
            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 1)
            self.assertIn("raw_exit_group_at_once", out)
            self.assertIn("1 new/grown, 0 stale/excess", out)

            # Adding a nested fn inside a function body is also caught.
            with open(os_unproved, "w", encoding="utf-8") as f:
                f.write("pub unsafe fn fork() -> isize { fn sneaky_nested() {} 0 }\nfn raw_fork() -> isize { 0 }\n")
            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 1)
            self.assertIn("sneaky_nested", out)

            # Functions inside `const` or `static` values (including closures and parenthesized blocks) are caught.
            with open(os_unproved, "w", encoding="utf-8") as f:
                f.write(
                    "pub unsafe fn fork() -> isize { 0 }\n"
                    "fn raw_fork() -> isize { 0 }\n"
                    "const X: u8 = { fn plant_const() -> u8 { 1 } plant_const() };\n"
                    "static F: fn() = || { fn plant_static() {} };\n"
                    "const Y: u8 = ({ fn plant_paren() -> u8 { 1 } plant_paren() });\n"
                )
            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 1)
            self.assertIn("plant_const", out)
            self.assertIn("plant_static", out)
            self.assertIn("plant_paren", out)
            self.assertIn("3 new/grown, 0 stale/excess", out)

            # Negated blocks (`= !{ ... }` and `if !{ ... }`) must not be misread as macro calls.
            with open(os_unproved, "w", encoding="utf-8") as f:
                f.write(
                    "pub unsafe fn fork() -> isize {\n"
                    "    let flag = !{ fn plant_neg_let() -> bool { true } plant_neg_let() };\n"
                    "    if !{ fn plant_neg_if() -> bool { false } plant_neg_if() } { 1 } else { flag as isize }\n"
                    "}\n"
                    "fn raw_fork() -> isize { 0 }\n"
                )
            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 1)
            self.assertIn("plant_neg_let", out)
            self.assertIn("plant_neg_if", out)
            self.assertIn("2 new/grown, 0 stale/excess", out)

            # Increasing the count of an already-recorded name also fails.
            with open(os_unproved, "w", encoding="utf-8") as f:
                f.write(
                    "pub unsafe fn fork() -> isize { 0 }\n"
                    "fn raw_fork() -> isize { 0 }\n"
                    "impl u8 { fn fork() -> isize { 1 } }\n"
                )
            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 1)
            self.assertIn("grew from 1 to 2", out)
        finally:
            tmp.cleanup()

    def test_same_count_name_swap_fails(self) -> None:
        tmp, root, lockfile = self.build_fixture()
        try:
            launch = os.path.join(root, "std/src/process/launch.rt")
            with open(launch, "w", encoding="utf-8") as f:
                f.write("pub fn exec_now() {}\n")
            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 1)
            self.assertIn("unrecorded function `exec_now`", out)
            self.assertIn("stale lockfile entry `std | process-launch | process/launch.rt | spawn`", out)
            self.assertIn("1 new/grown, 1 stale/excess", out)
        finally:
            tmp.cleanup()

    def test_removal_and_excess_count_fail_and_write_shrinks_only(self) -> None:
        tmp, root, lockfile = self.build_fixture()
        try:
            # Remove one fn completely and reduce one duplicate count from 2 to 1.
            with open(os.path.join(root, "std/src/os/unproved.rt"), "w", encoding="utf-8") as f:
                f.write("pub unsafe fn fork() -> isize { 0 }\n")
            ptr_path = os.path.join(root, "core/src/ptr/unproved.rt")
            with open(ptr_path, "r", encoding="utf-8") as f:
                text = f.read()
            with open(ptr_path, "w", encoding="utf-8") as f:
                f.write(text.replace("impl *const u8 {\n    pub unsafe fn read_volatile(self) -> u8 { 0 }\n}\n", ""))

            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 1)
            self.assertIn("stale lockfile entry `std | os-unproved | os/unproved.rt | raw_fork`", out)
            self.assertIn("excess count in lockfile for `core | ptr-unproved | ptr/unproved.rt | read_volatile`", out)
            self.assertIn("0 new/grown, 2 stale/excess", out)

            # `--write` shrinks cleanly, after which `--check` passes.
            code, _ = self.run_cli(root, lockfile, "--write")
            self.assertEqual(code, 0)
            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 0)
            self.assertIn("0 new/grown, 0 stale/excess", out)

            loaded = unproved.read_lockfile(lockfile)
            assert loaded is not None
            rows, errs = loaded
            self.assertEqual(errs, [])
            by_key = {r.key: r for r in rows}
            self.assertNotIn(("std", "os-unproved", "os/unproved.rt", "raw_fork"), by_key)
            self.assertEqual(by_key[("core", "ptr-unproved", "ptr/unproved.rt", "read_volatile")].count, 1)
            self.assertEqual(by_key[("core", "ptr-unproved", "ptr/unproved.rt", "read_volatile")].reason, "existing exception")
        finally:
            tmp.cleanup()

    def test_write_never_adds_entries_or_raises_counts(self) -> None:
        tmp, root, lockfile = self.build_fixture()
        try:
            # Simultaneously remove `raw_fork` AND add `brand_new` AND raise `spawn` from 1 to 2.
            with open(os.path.join(root, "std/src/os/unproved.rt"), "w", encoding="utf-8") as f:
                f.write("pub unsafe fn fork() -> isize { 0 }\nfn brand_new() {}\n")
            with open(os.path.join(root, "std/src/process/launch.rt"), "a", encoding="utf-8") as f:
                f.write("impl u8 { fn spawn() {} }\n")

            code, out = self.run_cli(root, lockfile, "--write")
            self.assertEqual(code, 1)
            self.assertIn("brand_new", out)
            self.assertIn("must be added manually with a reason", out)

            loaded = unproved.read_lockfile(lockfile)
            assert loaded is not None
            rows, errs = loaded
            self.assertEqual(errs, [])
            by_key = {r.key: r for r in rows}
            # Stale entry was shrunk away, but neither growth item was added or raised.
            self.assertNotIn(("std", "os-unproved", "os/unproved.rt", "raw_fork"), by_key)
            self.assertNotIn(("std", "os-unproved", "os/unproved.rt", "brand_new"), by_key)
            self.assertEqual(by_key[("std", "process-launch", "process/launch.rt", "spawn")].count, 1)

            # `--write` also refuses when the lockfile does not exist.
            missing = os.path.join(tmp.name, "missing.txt")
            code, out = self.run_cli(root, missing, "--write")
            self.assertEqual(code, 1)
            self.assertIn("only shrink an existing lockfile", out)
            self.assertFalse(os.path.exists(missing))
        finally:
            tmp.cleanup()

    def test_lockfile_requires_reasons_and_sorted_order(self) -> None:
        tmp, root, lockfile = self.build_fixture()
        try:
            with open(lockfile, encoding="utf-8") as f:
                lines = f.read().splitlines()
            header = [l for l in lines if l.startswith("#")]
            body = [l for l in lines if l.strip() and not l.startswith("#")]

            # Unsorted lockfile fails.
            unproved.write_text(lockfile, "\n".join(header + [body[1], body[0]] + body[2:]) + "\n")
            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 1)
            self.assertIn("not sorted", out)

            # Missing reason fails.
            no_reason = body[0].rsplit("|", 1)[0] + "|   "
            unproved.write_text(lockfile, "\n".join(header + [no_reason] + body[1:]) + "\n")
            code, out = self.run_cli(root, lockfile, "--check")
            self.assertEqual(code, 1)
            self.assertIn("missing reason", out)
        finally:
            tmp.cleanup()

    def test_unmatched_unproved_module_in_build_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "library")
            make_files(
                root,
                {
                    "demo/BUILD.bazel": 'load("//bazel:rules.bzl", "rattle_library")\nrattle_library(name = "demo", unproved = ["does-not-exist"])\n',
                    "demo/src/lib.rt": "pub fn ok() {}\n",
                },
            )
            with self.assertRaisesRegex(ValueError, "not found in src/: does-not-exist"):
                unproved.scan_library(root)

    def test_nested_submodule_inside_unproved_module_is_covered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "library")
            make_files(
                root,
                {
                    "demo/BUILD.bazel": 'load("//bazel:rules.bzl", "rattle_library")\nrattle_library(name = "demo", unproved = ["outer"])\n',
                    "demo/src/lib.rt": "mod outer;\n",
                    "demo/src/outer.rt": "mod child;\nmod rs_child;\nfn top() {}\n",
                    "demo/src/outer/child.rt": "fn leaf() {}\n",
                    "demo/src/outer/child.windows.rt": "fn win_leaf() {}\n",
                    "demo/src/outer/rs_child.rs": "fn rs_leaf() {}\n",
                },
            )
            self.assertEqual(
                unproved.scan_library(root),
                {
                    ("demo", "outer", "outer.rt", "top"): 1,
                    ("demo", "outer", "outer/child.rt", "leaf"): 1,
                    ("demo", "outer", "outer/child.windows.rt", "win_leaf"): 1,
                    ("demo", "outer", "outer/rs_child.rs", "rs_leaf"): 1,
                },
            )

    def test_edge_cases_from_review_hardening(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Missing --root fails rather than erasing the lockfile on --write.
            missing_root = os.path.join(tmp, "does_not_exist")
            lockfile = os.path.join(tmp, "unproved.txt")
            unproved.write_text(lockfile, unproved.HEADER + "demo | x | x.rt | f | 1 | keep\n")
            code, out = self.run_cli(missing_root, lockfile, "--write")
            self.assertEqual(code, 1)
            self.assertIn("does not exist", out)
            with open(lockfile, encoding="utf-8") as f:
                self.assertIn("demo | x | x.rt | f | 1 | keep", f.read())

            # Aliased load, array impl header, non-test cfg(testing), and #[path] children.
            root = os.path.join(tmp, "library")
            make_files(
                root,
                {
                    "demo/BUILD.bazel": 'load("//bazel:rules.bzl", lib = "rattle_library")\nlib(name = "demo", unproved = ["u"])\n',
                    "demo/src/lib.rt": '#[path = "custom/entry.rt"]\nmod u;\n',
                    "demo/src/custom/entry.rt": (
                        "mod sub;\n"
                        "trait Tr { fn arr_fn(); }\n"
                        "impl Tr for [u8; 1] { fn arr_fn() {} }\n"
                        "#[cfg(testing)]\n"
                        "fn kept_cfg_testing() {}\n"
                    ),
                    "demo/src/custom/sub.rt": "fn from_path_child() {}\n",
                },
            )
            self.assertEqual(
                unproved.scan_library(root),
                {
                    ("demo", "u", "custom/entry.rt", "arr_fn"): 2,
                    ("demo", "u", "custom/entry.rt", "kept_cfg_testing"): 1,
                    ("demo", "u", "custom/sub.rt", "from_path_child"): 1,
                },
            )

            # Keyword unpacking (`**`) in rattle_library(...) is rejected.
            bad_root = os.path.join(tmp, "bad_library")
            make_files(
                bad_root,
                {
                    "demo/BUILD.bazel": 'load("//bazel:rules.bzl", "rattle_library")\nrattle_library(name = "demo", **{"proved": False})\n',
                    "demo/src/lib.rt": "fn f() {}\n",
                },
            )
            with self.assertRaisesRegex(ValueError, "keyword unpacking"):
                unproved.scan_library(bad_root)

    def test_real_repository_lockfile_is_clean(self) -> None:
        code, out = self.run_cli(unproved.LIBRARY, unproved.LOCKFILE, "--check")
        self.assertEqual(code, 0, out)
        self.assertIn("0 new/grown, 0 stale/excess", out)


if __name__ == "__main__":
    unittest.main()
