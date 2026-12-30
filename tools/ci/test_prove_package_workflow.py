# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The workflow that runs `cargo-rattle prove` from the published package (prove-package.yml): the shape that was decided for it stays.

It runs by hand and once a week, never on a pull request (it tests what was published, not a change), it reads the repository and nothing
else, and it plants a fault for each of the cases, so that a check that can no longer fail is seen. workflow_rules.py keeps the
rules that hold for every workflow; this keeps what is true of this one.
"""
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROVE = ROOT / ".github/workflows/prove-package.yml"


# Stands in for prove_package.py: it answers the seven cases, and MODE names what it does wrong.
STAND_IN = """
import os, sys
CASE = {"true-refused": "proved", "false-accepted": "false", "again-refused": "again", "new-accepted": "new",
        "hole-closed": "hole", "byte-kept": "byte", "file-kept": "missing"}[sys.argv[sys.argv.index("--plant") + 1]]
mode = os.environ["MODE"]
for name in ("proved", "false", "again", "new", "hole", "byte", "missing"):
    failed = {"other": name == "hole", "none": False, "unseen": False, "two": name in (CASE, "new")}.get(mode, name == CASE)
    print(f"{'FAILED' if failed else 'ok    '}  {name}: exit status 0, 1.0 s")
    if failed:
        print("        | ok      proved: a line of the answer")
    if mode == "twice" and name == "again":
        print("ok      again: exit status 0, 1.0 s")
    if mode == "stops" and failed:
        sys.exit("it stopped")
sys.exit(mode not in ("unseen", "status"))
"""


def text(path):
    if not path.is_file():
        raise unittest.SkipTest(f"{path.name} is not in this tree")
    return path.read_text(encoding="utf-8")


def triggers(workflow):
    block = re.search(r"^on:\n((?:  .*\n|\n)+)", workflow, re.M).group(1)
    return set(re.findall(r"^  ([a-z_]+):", block, re.M))


def jobs(workflow):
    """{job id: its text}, from the `jobs:` key to the end."""
    body = workflow[workflow.index("\njobs:\n") + 1:]
    parts = re.split(r"^  ([A-Za-z0-9_-]+):\n", body, flags=re.M)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


class Shape(unittest.TestCase):
    def each(self):
        yield PROVE.name, text(PROVE)

    def test_it_runs_by_hand_and_once_a_week_and_for_nothing_else(self):
        for name, workflow in self.each():
            self.assertEqual(triggers(workflow), {"workflow_dispatch", "schedule"}, name)
            crons = re.findall(r'cron:\s*"([^"]+)"', workflow)
            self.assertEqual(len(crons), 1, name)
            minute, hour, day, month, week = crons[0].split()
            self.assertTrue(minute.isdigit() and hour.isdigit() and day == "*" and month == "*" and week.isdigit(), f"{name}: once a week: {crons[0]}")

    def test_it_starts_with_no_permission_and_each_job_reads_the_repository_only(self):
        for name, workflow in self.each():
            self.assertRegex(workflow, r"(?m)^permissions: \{\}$", name)
            for job, body in jobs(workflow).items():
                self.assertEqual(re.findall(r"(?m)^    permissions:\n((?:      .*\n)+)", body), ["      contents: read\n"], f"{name} {job}")

    def test_it_uses_no_secret(self):
        for name, workflow in self.each():
            self.assertNotIn("secrets.", workflow, name)

    def test_one_run_at_a_time_and_none_is_cancelled_for_a_newer_one(self):
        for name, workflow in self.each():
            self.assertRegex(workflow, r"(?m)^concurrency:\n  group: [\w-]+\n  cancel-in-progress: false$", name)


class ProvePackage(unittest.TestCase):
    def setUp(self):
        self.workflow = text(PROVE)

    def test_it_takes_nothing_but_the_script_from_the_repository(self):
        self.assertIn("sparse-checkout: .github/scripts", self.workflow)
        self.assertIn("rm -rf .github", self.workflow)

    def test_it_runs_the_real_check_and_then_each_planted_fault(self):
        self.assertIn("run package/rattle-x86_64-linux\n", self.workflow)
        self.assertIn("for pair in true-refused:proved false-accepted:false again-refused:again new-accepted:new hole-closed:hole byte-kept:byte "
                      "file-kept:missing; do", self.workflow)
        self.assertIn('--plant "$plant"', self.workflow)
        self.assertIn("the check did not notice the planted fault", self.workflow)
        self.assertIn('if [ "$cases" != "proved false again new hole byte missing" ]; then', self.workflow)
        self.assertIn("""if [ "$(grep '^FAILED' "plant-$plant.txt" | cut -d: -f1)" != "FAILED  $case" ]; then""", self.workflow)

    @unittest.skipIf(os.name == "nt" or not shutil.which("bash"), "the step runs in bash on Linux")
    def test_a_planted_run_counts_only_if_each_case_answers_once_and_its_own_alone_fails(self):
        step = self.workflow[self.workflow.index("          for pair in "):]
        loop = textwrap.dedent(step[:step.index("\n          done\n")] + "\n          done\n")
        for mode, status, said in (("right", 0, "planted fault file-kept: the check failed, as it must"),
                                   ("unseen", 1, "the check did not notice the planted fault true-refused"),
                                   ("status", 1, "the check did not notice the planted fault true-refused"),
                                   ("stops", 1, "did not answer each case once: proved\n"),
                                   ("twice", 1, "did not answer each case once: proved false again again new hole byte missing\n"),
                                   ("other", 1, "the planted fault true-refused did not fail the case proved alone"),
                                   ("two", 1, "the planted fault true-refused did not fail the case proved alone"),
                                   ("none", 1, "the planted fault true-refused did not fail the case proved alone")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                tools = Path(folder, "tools")
                tools.mkdir()
                (tools / "prove_package.py").write_text(STAND_IN, encoding="utf-8")
                done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", loop], cwd=folder, env={**os.environ, "MODE": mode},
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
                self.assertEqual(done.returncode, status, done.stdout)
                self.assertIn(said, done.stdout)
                self.assertEqual(len(re.findall(r"(?m)^planted fault ", done.stdout)), 7 if mode == "right" else 0)

    def test_the_planted_faults_are_the_ones_the_script_knows(self):
        script = text(ROOT / ".github/scripts/prove_package.py")
        plants = re.search(r"PLANTS = \(([^)]*)\)", script).group(1)
        self.assertEqual(re.findall(r'"([\w-]+)"', plants), ["true-refused", "false-accepted", "again-refused", "new-accepted", "hole-closed", "byte-kept", "file-kept"])




if __name__ == "__main__":
    unittest.main()
