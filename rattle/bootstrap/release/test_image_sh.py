#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Runs build_image of ../steps.sh in a small tree in a temporary folder, with a stand-in for Cargo.

It checks that Cargo runs under $RUN_UNDER, that all that it is told to write lies in stage 2's folder, and that no link which a
stage left there is followed. Needs bash and GNU tools."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

# (the mark is a file, since build_image gives Cargo none of the caller's variables)
WRAPPER = """#!/bin/sh
: > "${0%/*}/wrapped"
"$@"
status=$?
rm "${0%/*}/wrapped"
exit $status
"""

CARGO = r"""#!/usr/bin/env bash
tmp=${0%/bin/*}
[ -e "$tmp/wrapped" ] || : > "$tmp/unwrapped"
while [ $# -gt 0 ]; do
  case $1 in
    --target-dir) target=$2;;
    --manifest-path) manifest=$2;;
  esac
  shift
done
printf '%s\n' "$target" "$manifest" "$TMPDIR" > "$tmp/told"
mkdir -p "$target/x86_64-unknown-linux-musl/release"
echo image > "$target/x86_64-unknown-linux-musl/release/image"
[ -z "$(cat "$tmp/link" 2> /dev/null)" ] || ln -sf "$tmp/private" "$target/x86_64-unknown-linux-musl/release/image"
: > "${manifest%/*}/Cargo.lock"
"""


@unittest.skipUnless(shutil.which("bash") and os.name == "posix", "needs bash and GNU tools")
class Image(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.rattle = self.tmp / "tree" / "rattle"
        for name, text in (("bazel/rust.bzl", '"-Copt-level=3"\n'), ("bootstrap/image/Cargo.toml", ""),
                           ("bootstrap/image/main.rs", ""), ("build/stage2/antt.shims", ""),
                           ("build/stage2/rattle.imports", ""), ("../antt/Cargo.lock", "")):
            self.write(self.rattle / name, text)
        shutil.copy(HERE.parent / "steps.sh", self.rattle / "bootstrap" / "steps.sh")
        self.write(self.tmp / "bin" / "cargo", CARGO)
        self.write(self.tmp / "wrap", WRAPPER)

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def build(self):
        env = dict(os.environ, RUN_UNDER=str(self.tmp / "wrap"), RATTLE_COMMIT="none",
                   PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}")
        return subprocess.run(["bash", "-euo", "pipefail", "-c", "source bootstrap/steps.sh; build_image"],
                              cwd=self.rattle, env=env, capture_output=True, text=True)

    def test_cargo_runs_under_the_sandbox_and_writes_in_the_stage(self):
        done = self.build()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((self.tmp / "unwrapped").exists(), "Cargo ran outside $RUN_UNDER")
        for path in (self.tmp / "told").read_text().splitlines():
            self.assertTrue(path.startswith(f"{self.rattle}/build/stage2/"), path)
        self.assertEqual((self.rattle / "build/cargo/x86_64-unknown-linux-musl/release/image").read_text(), "image\n")

    def test_a_link_that_a_stage_left_is_not_followed(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.rattle / "build/stage2/image-build").symlink_to(outside)
        done = self.build()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(list(outside.iterdir()), [])

    def test_an_image_that_is_a_link_is_refused(self):
        self.write(self.tmp / "private", "private\n")
        self.write(self.tmp / "link", "yes\n")
        done = self.build()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("is not a plain file", done.stderr)
        self.assertFalse((self.rattle / "build/cargo/x86_64-unknown-linux-musl/release/image").exists())


if __name__ == "__main__":
    unittest.main()
