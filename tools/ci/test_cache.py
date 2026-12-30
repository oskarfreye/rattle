# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of tools/cache.py: it changes only its own lines, in the worktrees it is meant for."""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cache as C  # noqa: E402

OWN = "build --jobs=4\n# mine\n"


class Lines(unittest.TestCase):
    def test_on_twice_is_on_once_and_off_gives_the_file_back(self):
        for own in ("", OWN, "build --jobs=4"):
            once = C.turned_on(own, "8G")
            self.assertEqual(C.turned_on(once, "8G"), once)
            self.assertEqual(C.without(once).rstrip("\n"), own.rstrip("\n"))

    def test_a_new_limit_replaces_the_old_one(self):
        text = C.turned_on(C.turned_on(OWN, "8G"), "4G")
        self.assertIn("gc_max_size=4G\n", text)
        self.assertNotIn("8G", text)

    def test_a_cache_of_your_own_is_not_overruled(self):
        for line in ("build --disk_cache=/x\n", "common --remote_cache=http://x\n", "build:a --jobs=1 --disk_cache=/x\n"):
            with self.assertRaises(ValueError):
                C.turned_on(line, "8G")
        C.turned_on("# build --disk_cache=/x\n", "8G")

    def test_every_checkout_makes_the_same_steps(self):
        self.assertIn("build --define=step_caches=drop\n", C.block("8G"))


class Worktrees(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve() / "home"
        self.home.mkdir()
        self.main, self.second = self.home.parent / "main", self.home.parent / "a second one"
        (self.main / "rattle").mkdir(parents=True)
        (self.main / "rattle/MODULE.bazel").write_text("")
        (self.main / "rattle/.gitignore").write_text("/user.bazelrc\n")
        for command in (["init", "-q"], ["add", "."], ["-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "x"],
                        ["worktree", "add", "-q", "--detach", str(self.second)]):
            subprocess.run(["git", *command], cwd=self.main, check=True, capture_output=True)
        home = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        home.start()
        self.addCleanup(home.stop)

    def run_it(self, *args, platform="linux"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return C.main(list(args), root=self.main, platform=platform), out.getvalue()

    def on(self):
        return [(tree / "rattle/user.bazelrc").exists() for tree in (self.main, self.second)]

    def test_on_and_off_reach_every_worktree_and_git_sees_no_change(self):
        self.assertEqual(self.run_it("on")[0], 0)
        self.assertEqual(self.on(), [True, True])
        self.assertTrue((self.home / ".cache/rattle/bazel").is_dir())
        self.assertEqual(subprocess.check_output(["git", "status", "--porcelain"], cwd=self.main), b"")
        self.assertEqual(self.run_it("off")[0], 0)
        self.assertEqual(self.on(), [False, False])
        self.assertTrue((self.home / ".cache/rattle/bazel").is_dir(), "off keeps the folder")

    def test_here_changes_only_this_worktree(self):
        self.run_it("on")
        self.run_it("off", "--here")
        self.assertEqual(self.on(), [False, True])

    def test_delete_takes_the_folder(self):
        self.run_it("on")
        (self.home / ".cache/rattle/bazel/x").write_text("x")
        code, said = self.run_it("off", "--delete")
        self.assertEqual((code, (self.home / ".cache/rattle/bazel").exists()), (0, False))
        self.assertIn("nothing kept", said)

    def test_status_changes_nothing(self):
        self.assertIn("off", self.run_it("status")[1])
        self.assertEqual(self.on(), [False, False])
        self.assertFalse((self.home / ".cache").exists())

    def test_your_own_cache_is_named_and_left(self):
        rc = self.main / "rattle/user.bazelrc"
        rc.write_text("build --disk_cache=/x\n")
        code, said = self.run_it("on")
        self.assertEqual((code, rc.read_text()), (1, "build --disk_cache=/x\n"))
        self.assertIn("left alone", said)
        self.assertTrue((self.second / "rattle/user.bazelrc").exists())

    def test_the_rc_names_the_folder_expanded(self):
        # Bazel would expand a ~ from the account's passwd home and this tool from $HOME; with a HOME of
        # its own the two would be different folders, so the rc names the folder this tool expands to.
        self.run_it("on")
        text = (self.main / "rattle/user.bazelrc").read_text()
        self.assertIn(f"build --disk_cache={Path(C.FOLDER).expanduser()}\n", text)
        self.assertNotIn("~", text)

    def test_off_says_so_when_a_line_still_sets_a_cache(self):
        # Without its last marker off cannot find its block; it must not say "off" while a line sets a
        # cache, but say so and leave the line for its owner.
        self.run_it("on")
        rc = self.main / "rattle/user.bazelrc"
        rc.write_text(rc.read_text().replace(C.LAST + "\n", ""))
        code, said = self.run_it("off", "--here")
        self.assertEqual(code, 1)
        self.assertIn("still sets a cache", said)
        self.assertIn("--disk_cache", rc.read_text())
        self.assertIn(f"{self.main}: on\n", said)

    @unittest.skipUnless(sys.platform.startswith("linux"), "a folder's mode is a Linux thing")
    def test_the_folder_is_private(self):
        self.run_it("on")
        self.assertEqual((self.home / ".cache/rattle/bazel").stat().st_mode & 0o777, 0o700)

    def test_elsewhere_than_on_linux_it_says_so(self):
        code, said = self.run_it("on", platform="win32")
        self.assertEqual((code, self.on()), (2, [False, False]))
        self.assertIn("WSL", said)


if __name__ == "__main__":
    unittest.main()
