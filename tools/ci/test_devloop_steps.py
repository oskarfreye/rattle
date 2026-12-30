# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""antt/devloop.sh: the static checks that run side by side each fail the script, and the release step reads
the crates that Rattle links with warnings denied. Stand-ins answer for python3 and cargo: nothing is compiled."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "antt" / "devloop.sh"

SIDE_BY_SIDE = ("places.py --check", "american.py --check", "paste_back.py --cases", "sweep.py --cases",
                "limit_ladder.py --cases", "own_library_paths.py --check")

# PLANT names the check that fails. MARKS, if set, has each of the six wait until all six have begun.
PYTHON = r"""#!/usr/bin/env bash
name=${1##*/} mine=
for c in "places.py --check" "american.py --check" "paste_back.py --cases" "sweep.py --cases" \
         "limit_ladder.py --cases" "own_library_paths.py --check"; do
  [[ "$name $2" != "$c" ]] || mine=$c
done
[[ -n $mine ]] || exit 0
[[ ${PLANT:-} != "$mine" ]] || exit 1
[[ -n ${MARKS:-} ]] || exit 0
touch "$MARKS/$name"
for _ in $(seq 100); do
  [[ -e $MARKS/late ]] && exit 0
  [[ $(find "$MARKS" -name '*.py' | wc -l) -eq 6 ]] && { echo x >>"$MARKS/met"; exit 0; }
  sleep 0.1
done
touch "$MARKS/late"
"""

LINKED = "appendvec bytes formats ide judge terms matches text tree values refiner tactics elab".split()


def bash_has_associative_arrays():
    bash = shutil.which("bash")
    return bool(bash) and subprocess.run([bash, "-c", "declare -A a"], capture_output=True).returncode == 0


@unittest.skipUnless(bash_has_associative_arrays() and sys.platform != "win32", "devloop.sh needs bash 4 on Linux or a Mac")
class StaticChecks(unittest.TestCase):
    """The part of devloop.sh before its first compile, run whole in an empty folder."""

    def run_checks(self, folder, plant="", serial="", marks=False):
        root = Path(folder)
        (root / "antt/tools/workspace").mkdir(parents=True, exist_ok=True)
        (root / "bin").mkdir(exist_ok=True)
        (root / "marks").mkdir(exist_ok=True)
        text = SCRIPT.read_text(encoding="utf-8")
        cut = text.index("\n# What the lanes do")
        (root / "antt/devloop.sh").write_text(text[:cut] + "\n", encoding="utf-8")
        (root / "antt/tools/workspace/own-workspace.sh").write_text(
            "own_workspace() { :; }\nleave_own_workspace() { :; }\n", encoding="utf-8")
        for name, body in (("cargo", "#!/bin/sh\nexit 0\n"), ("python3", PYTHON)):
            (root / "bin" / name).write_text(body, encoding="utf-8")
            (root / "bin" / name).chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k not in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS")}
        env.update(PATH=f"{root / 'bin'}{os.pathsep}{env['PATH']}", DEVLOOP_TARGET_DIR=str(root / "target"),
                   FMT_CHECK="1", PLANT=plant, DEVLOOP_SERIAL=serial, MARKS=str(root / "marks") if marks else "")
        return subprocess.run([shutil.which("bash"), str(root / "antt/devloop.sh")], env=env,
                              capture_output=True, text=True, timeout=120)

    def test_the_six_static_checks_run_at_the_same_time(self):
        with tempfile.TemporaryDirectory() as folder:
            out = self.run_checks(folder, marks=True)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            met = Path(folder, "marks/met")
            self.assertEqual(len(met.read_text().split()) if met.exists() else 0, len(SIDE_BY_SIDE))

    def test_each_static_check_that_fails_fails_the_script(self):
        for plant in SIDE_BY_SIDE:
            for serial in ("", "1"):
                with self.subTest(plant=plant, serial=serial), tempfile.TemporaryDirectory() as folder:
                    self.assertNotEqual(self.run_checks(folder, plant=plant, serial=serial).returncode, 0)


@unittest.skipUnless(bash_has_associative_arrays() and sys.platform != "win32", "devloop.sh needs bash 4 on Linux or a Mac")
class ReleaseStep(unittest.TestCase):
    def calls(self, crate, scope):
        text = SCRIPT.read_text(encoding="utf-8")
        start = text.index("\nthe_release_profile() {")
        function = text[start:text.index("\n}\n", start) + 3]
        script = "\n".join([
            "set -euo pipefail", function, 'cargo() { echo "cargo $*" >>"$CALLS"; }',
            f"CRATE={crate!r} SCOPE=({scope}) OF_THE_ELABORATOR=1 API_MISUSE=", "the_release_profile >/dev/null"])
        with tempfile.TemporaryDirectory() as folder:
            calls = Path(folder, "calls")
            subprocess.run([shutil.which("bash"), "-c", script], env=dict(os.environ, CALLS=str(calls)), check=True)
            return [line.split() for line in calls.read_text().splitlines()]

    def test_one_call_of_clippy_denies_warnings_in_every_crate_that_rattle_links(self):
        for crate, scope in (("", "--workspace"), ("antt-tree", "-p antt-tree")):
            with self.subTest(crate=crate):
                calls = self.calls(crate, scope)
                self.assertEqual(len(calls), 1)
                words = calls[0]
                self.assertEqual((words[1], words[-3:]), ("clippy", ["--", "-D", "warnings"]))
                self.assertIn("--release", words)
                if "--workspace" not in words:
                    self.assertLessEqual({f"antt-{c}" for c in LINKED}, set(words))


if __name__ == "__main__":
    unittest.main()
