# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of tools/ci/red.py that need no network.

Most logs are excerpts of real CI logs, with their time stamps and colours kept as they were; a case whose log is made up to
plant one form of failure says `Made up` above it. Each case asks what the reader and the report make of it: what is named,
what is left out, and what command would repeat it. No command is run; `commands` only builds them."""
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import red  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def reading(log, job="this log"):
    return red.read(log, job)


class Bazel(unittest.TestCase):
    def test_a_failed_theorem_is_the_cause_and_its_tests_follow(self):
        # Made up: the lines around a real theorem failure, cut to one goal.
        log = """ERROR: /home/runner/work/rattle/rattle/rattle/compiler/cli/BUILD.bazel:8:15: Checking the theorem of //compiler/cli:cli failed: (Exit 1): rattle failed: error executing RattleTheorem command
  error: `disk-write_executable_bytes` has goals that its tactic doesn't prove
   --> compiler/cli/rattle/src/build/incremental.rt:62:10
//compiler/cli:cli_test                                         FAILED TO BUILD
"""
        got = reading(log, "Rattle proofs, shard 1 of 16")
        self.assertEqual([f.kind for f in got.failures], ["theorem"])
        self.assertEqual(got.failures[0].name, "//compiler/cli:cli")
        self.assertIn("compiler/cli/rattle/src/build/incremental.rt:62:10", "\n".join(got.failures[0].why))
        self.assertEqual(got.unbuilt, ["//compiler/cli:cli_test"])

    def test_a_typing_failure_of_a_program_is_repeated_by_its_verdict_and_not_by_a_dev_target(self):
        # Made up: a typing step of a crate that has a .dev target.
        log = "ERROR: /r/BUILD:1:1: Checking the typing of //compiler/cli/rattle:rattle.crate failed: (Exit 1)\n  error: bad type\n"
        got = reading(log)
        self.assertEqual([f.kind for f in got.failures], ["typing"])
        texts = [c.text() for c in red.commands(got.failures, ROOT)]
        # The build of rattle.crate would leave its typing out.
        self.assertTrue(any("bazel build" in t and "rattle_verdict_test" in t for t in texts), texts)
        self.assertFalse(any("rattle.crate" in t for t in texts), texts)
        self.assertFalse(any(".dev" in t for t in texts), texts)

    def test_a_test_that_only_failed_once_is_flaky_and_is_not_the_cause(self):
        # Made up: one real FLAKY line after a theorem failure.
        log = """ERROR: /home/runner/work/rattle/rattle/rattle/compiler/cli/BUILD.bazel:8:15: Checking the theorem of //compiler/cli:cli failed: (Exit 1): rattle failed
  error: real fault
//tests/prover:edited_test                       FLAKY in 1 out of 2 in 46.3s (failed on the first try, passed on the second)
"""
        got = reading(log)
        self.assertEqual([f.kind for f in got.failures], ["theorem"])
        self.assertEqual(list(got.flaky), ["//tests/prover:edited_test"])
        whole = red.joined([got])
        self.assertNotIn("//tests/prover:edited_test", [f.name for f in whole.failures])

    def test_times_colours_hidden_blocks_and_clean_up_are_not_read(self):
        # Made up: one hidden block and a clean-up step around a theorem failure.
        log = ("2026-12-27T10:00:00.1234567Z \x1b[31mERROR: /r/r/BUILD:1:2: Checking the theorem of //x:y failed: (Exit 1)\x1b[0m\n"
               "  error: fault\n##[group]\nERROR: /r/BUILD:9:9: Checking the theorem of //evil:bad failed: (Exit 1)\n##[endgroup]\n"
               "Post job cleanup.\nERROR: /r/BUILD:3:3: Checking the theorem of //after:cleanup failed: (Exit 1)\n")
        got = reading(log)
        self.assertEqual([f.name for f in got.failures], ["//x:y"])

    def test_a_test_that_ran_and_failed_has_its_output_as_the_reason(self):
        # Made up: a test output block of Bazel's form.
        log = """//tests/dialect/panic_thread:panic_thread_test          FAILED in 1 out of 1 in 2.0s
==================== Test output for //tests/dialect/panic_thread:panic_thread_test:
thread 'main' panicked at src/main.rt:3:5: attempt to add with overflow
================================================================================
"""
        got = reading(log)
        self.assertEqual([f.kind for f in got.failures], ["test"])
        self.assertIn("panicked at", " ".join(got.failures[0].why))

    def test_a_machine_that_broke_off_is_not_a_fault_of_the_code(self):
        # Made up: the two runner error lines.
        for line in ("##[error]The runner has received a shutdown signal. This can happen when the runner service is stopped.",
                     "##[error]The job exceeded the maximum execution time. Please check your job's timeout."):
            got = reading(line)
            self.assertEqual([f.kind for f in got.failures], ["machine"], line)
            self.assertEqual(red.judge(got.failures[0], [], None)[0], "the machine")
        timed_out = red.Failure("machine", "x", why=["The job exceeded the maximum execution time."])
        self.assertIn("hang can be the change's fault", red.judge(timed_out, [], None)[1])
        self.assertNotIn("no verdict", red.judge(timed_out, [], None)[1])

    def test_ci_ok_red_without_a_job_is_named(self):
        # Made up: a ci-ok step with only its exit code.
        got = reading("##[error]Process completed with exit code 1.\n", "ci-ok")
        self.assertEqual([f.kind for f in got.failures], ["gate"])

    def test_ci_ok_that_is_red_because_a_job_was_cancelled_says_what_ci_ok_says(self):
        # Made up: the job summary ci-ok writes when a job is cancelled.
        log = """## ci-ok

**Not green.**

- the job "stack-tests" was cancelled: a cancelled job counts as failed
##[error]Process completed with exit code 1.
"""
        got = reading(log, "ci-ok")
        self.assertEqual([f.kind for f in got.failures], ["gate"])
        who, why = red.judge(got.failures[0], [], None)
        self.assertEqual(who, "CI's rules")
        self.assertIn("stack-tests", why)
        self.assertIn("cancelled", why)
        self.assertNotIn("every test that ran passed", why)

    def test_the_merge_commit_is_read_from_the_checkout_group_not_from_a_test_print(self):
        # The real shape: the checkout step's own group, and inside it `Checking out the ref`, where git
        # prints the line. The step's `Run actions/checkout@...` group does not hold it.
        real = """2026-12-22T15:32:53.0053103Z ##[group]Run actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
2026-12-22T15:32:53.0054639Z ##[group]Checking out the ref
2026-12-22T15:32:53.0060000Z   git switch -c <new-branch-name>
2026-12-22T15:32:53.0070000Z HEAD is now at 227500cbe Merge ca48ca85bf367821571061ab01950f900dbd6a99 into e5906128bc5926482fe222d1b9110dbbd4429118
2026-12-22T15:32:53.0124140Z ##[endgroup]
2026-12-22T15:32:53.0124140Z ##[endgroup]
"""
        got = reading(real)
        self.assertEqual(got.merge, ("ca48ca85bf367821571061ab01950f900dbd6a99", "e5906128bc5926482fe222d1b9110dbbd4429118"))
        # Under the step's own group git does not print it, and a test that prints the line is not the checkout.
        for wrong in ("##[group]Run actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n"
                      "HEAD is now at 227500cbe Merge "
                      "ca48ca85bf367821571061ab01950f900dbd6a99 into e5906128bc5926482fe222d1b9110dbbd4429118\n"
                      "##[endgroup]\n",
                      "HEAD is now at 227500cbe Merge "
                      "ca48ca85bf367821571061ab01950f900dbd6a99 into e5906128bc5926482fe222d1b9110dbbd4429118\n",
                      "##[group]Run a test\nHEAD is now at 227500cbe Merge "
                      "ca48ca85bf367821571061ab01950f900dbd6a99 into e5906128bc5926482fe222d1b9110dbbd4429118\n"
                      "##[endgroup]\n"):
            self.assertEqual(reading(wrong).merge, (), wrong)

    def test_a_name_from_a_log_that_is_not_a_name_reaches_no_command(self):
        # Made up: a crafted label that must not be read as one at all.
        got = reading("ERROR: /r/BUILD:1:1: Checking the theorem of //x:$(rm -rf /) failed: (Exit 1)\n  error: fault\n")
        self.assertEqual([f.kind for f in got.failures], ["other"])

    def test_labels_of_another_workspace_keep_it(self):
        # Made up: the workspace line of a tests shard.
        log = """tests shard 6/12: 23 target(s) of tests, about 12 s
ERROR: /r/tests/BUILD:2:2: Checking the theorem of //tests/dialect/x:x failed: (Exit 1)
  error: fault
"""
        got = reading(log)
        self.assertEqual(got.failures[0].where, "tests")


class CheckPy(unittest.TestCase):
    def test_a_step_with_named_tests_names_the_tests(self):
        # Made up: tools/check.py's unittest output for one step.
        log = """FAILED   tests-ci (118 s)
    FAIL: test_x (test_steps.Threads.test_x)
    ----------------------------------------------------------------------
    Traceback (most recent call last):
      File "tools/ci/test_steps.py", line 12, in test_x
    AssertionError: 3 != 4
    ----------------------------------------------------------------------
    FAILED (failures=1)
    run it alone: python3 tools/check.py --only tests-ci
"""
        got = reading(log, "Repository scripts")
        self.assertEqual([(f.kind, f.name) for f in got.failures], [("python", "test_steps.Threads.test_x")])

    def test_a_step_without_named_tests_is_the_step(self):
        # Made up: a step failure without named tests.
        log = "FAILED   tests-fuzz (127 s)\n    error: boom\n    run it alone: python3 tools/check.py --only tests-fuzz\n"
        got = reading(log)
        self.assertEqual([(f.kind, f.name) for f in got.failures], [("step", "tests-fuzz")])


class Controls(unittest.TestCase):
    def test_a_planted_bug_that_was_not_caught_names_the_crate_and_the_tests(self):
        # Excerpt of a real stack control log: the path has no stack/ prefix there.
        log = """2026-12-22T14:45:19.3013634Z FAIL mail/src/smtp.rs: _ => Ok(()), -> a_reply_to_auth_other_than_235_is_not_a_sign_in
2026-12-22T14:45:19.3072713Z      errored: wanted only a_reply_to_auth_other_than_235_is_not_a_sign_in to fail
"""
        got = reading(log, "Stack controls")
        self.assertEqual([(f.kind, f.name, f.where) for f in got.failures],
                         [("control", "mail/src/smtp.rs -> a_reply_to_auth_other_than_235_is_not_a_sign_in", "mail")])

    def test_a_stack_crate_whose_tests_failed(self):
        # Made up: the stack-tests step output for one crate.
        log = """FAILED   stack-tests (420 s)
    == json
    thread 'main' panicked at 'assertion failed'
    test result: FAILED. 3 passed; 1 failed
    run it alone: python3 tools/check.py --only stack-tests
"""
        got = reading(log)
        self.assertEqual([(f.kind, f.name) for f in got.failures], [("stack", "json")])


class Commands(unittest.TestCase):
    def commands(self, failures, load_controls=True):
        return red.commands(failures, ROOT, load_controls)

    def test_a_theorem_is_repeated_alone_through_its_target(self):
        f = red.Failure("theorem", "//compiler/antt:antt", "rattle", ["error: fault"])
        texts = [c.text() for c in self.commands([f])]
        self.assertTrue(any("antt_test" in t and "bazel" in t for t in texts), texts)

    def test_a_crate_without_a_theorem_test_is_rechecked_with_its_dev_target(self):
        f = red.Failure("theorem", "//compiler/cli/rattle:rattle.crate", "rattle", ["error: fault"])
        got = [c for c in self.commands([f]) if c.argv[0] == "bazel"]
        self.assertTrue(any("rattle.dev" in t for c in got for t in c.argv), got)
        self.assertTrue(all(c.trial for c in got), got)

    def test_a_crate_that_does_not_prove_on_build_gets_the_test_that_needs_its_proof(self):
        for kind in ("theorem", "typing"):
            f = red.Failure(kind, "//compiler/antt:antt", "rattle", ["error: fault"])
            got = self.commands([f])
            self.assertEqual([c.argv[-1] for c in got], ["//compiler/antt:antt_test"], kind)
            self.assertEqual(red.unrepeated([f], ROOT), [])

    def test_a_proof_that_no_target_here_repeats_gets_no_command_and_is_named(self):
        root = Path(tempfile.mkdtemp(prefix="red-proves-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "rattle/a").mkdir(parents=True)
        (root / "rattle/a/BUILD.bazel").write_text(
            'rattle_library(\n    name = "late",\n    proves_on_build = False,\n)\nrattle_library(\n    name = "now",\n)\n'
            'printed_crate(\n    name = "table",\n)\n', encoding="utf-8")
        late, now, table = (red.Failure("typing", f"//a:{name}", "rattle", ["error: fault"]) for name in ("late", "now", "table"))
        with mock.patch.object(red.bazel_select, "local_lock", return_value="--lockfile_mode=off"):
            got = red.commands([late, now, table], root)
        self.assertEqual([c.argv[-1] for c in got], ["//a:now"])
        self.assertEqual(red.unrepeated([late, now, table], root), [late, table])

    def test_no_shell_anywhere_and_names_checked(self):
        f = red.Failure("test", "//tests/dialect/x:x_test", "tests", ["error: fault"])
        for c in self.commands([f]):
            self.assertIsInstance(c.argv, list)
            for word in c.argv:
                self.assertNotRegex(word, r"[;&|`$><\n\r'\"\\]", word)

    def test_a_name_that_is_not_a_name_does_not_reach_a_command(self):
        with self.assertRaises(ValueError):
            self.commands([red.Failure("test", "//x:$(rm -rf /)", "rattle", ["error: fault"])])

    def test_two_failures_of_one_workspace_one_command(self):
        first = red.Failure("test", "//tests/a:a_test", "rattle", ["error: one"])
        second = red.Failure("test", "//tests/b:b_test", "rattle", ["error: two"])
        got = [c for c in self.commands([first, second]) if c.argv[:2] == ["bazel", "test"]]
        self.assertEqual(len(got), 1)
        self.assertIn("//tests/a:a_test", got[0].argv)
        self.assertIn("//tests/b:b_test", got[0].argv)

    def test_two_failures_that_share_one_command_keep_both_names(self):
        first = red.Failure("python", "test_dup_one.T.x", "tests-ci", ["error: one"])
        second = red.Failure("python", "test_dup_two.T.y", "tests-ci", ["error: two"])
        got = [c for c in self.commands([first, second]) if "tools/check.py" in c.argv]
        self.assertEqual(len(got), 1)
        self.assertEqual(sorted(got[0].failures), ["test_dup_one.T.x", "test_dup_two.T.y"])

    def test_printing_a_control_command_does_not_import_the_checkouts_controls_py(self):
        f = red.Failure("control", "mail/src/smtp.rs -> some_test", "mail", ["errored: ..."])
        with mock.patch.object(red.importlib.util, "spec_from_file_location", side_effect=AssertionError("imported")):
            got = self.commands([f], load_controls=False)
        self.assertEqual(got[0].argv, [red.PYTHON, "stack/controls.py", "mail"])
        self.assertEqual(got[0].failures, [f.name])


class FakeGitHub:
    """Enough of red.GitHub for report, change_of and elsewhere, with answers held in dicts."""

    def __init__(self, runs=(), jobs=None, logs=None, files=None, pulls=None):
        self.repo = "owner/repo"
        self.runs = {int(r["id"]): r for r in runs}
        self.jobs = jobs or {}
        self.logs = logs or {}
        self.files = files or {}
        self.pulls = pulls or {}

    def get(self, path, what="such page"):
        self.last = path
        bare = path.split("?", 1)[0]
        m = re.fullmatch(r"actions/runs/(\d+)", bare)
        if m:
            return self.runs[int(m.group(1))]
        m = re.fullmatch(r"actions/runs/(\d+)/jobs", bare)
        if m:
            return {"jobs": self.jobs.get(int(m.group(1)), [])}
        m = re.fullmatch(r"pulls/(\d+)", bare)
        if m:
            return self.pulls[int(m.group(1))]
        m = re.fullmatch(r"pulls/(\d+)/files", bare)
        if m:
            return self.files.get(("pull", int(m.group(1))), [])
        m = re.fullmatch(r"commits/([0-9a-f]+)/files", bare)
        if m:
            return {"files": self.files.get(("commit", m.group(1)), [])}
        m = re.fullmatch(r"commits/([0-9a-f]+)/pulls", bare)
        if m:
            return []
        raise AssertionError(f"unexpected question {path}")

    def pages(self, path, key=None, most=30):
        got = self.get(f"{path}{'&' if '?' in path else '?'}per_page=100&page=1")
        got = got[key] if key else got
        return got

    def log(self, job_id):
        return self.logs.get(int(job_id))

    def notes(self, job_id):
        return []


def fake_options(run=False, no_compare=True):
    return SimpleNamespace(run=run, no_compare=no_compare, own_compiler=False)


def make_run(conclusion="failure", status="completed", run_id=1, name="ci", branch="feat", sha="a" * 40):
    return {"id": run_id, "name": name, "workflow_id": 7, "status": status, "conclusion": conclusion, "head_sha": sha,
            "head_branch": branch, "event": "pull_request", "created_at": "2026-12-27T10:00:00Z",
            "html_url": f"https://github.com/owner/repo/actions/runs/{run_id}", "pull_requests": []}


class Report(unittest.TestCase):
    def report(self, gh, word="https://github.com/owner/repo/actions/runs/1"):
        buf = io.StringIO()
        with redirect_stdout(buf):
            status = red.report(ROOT, gh, word, fake_options())
        return status, buf.getvalue()

    def test_a_run_waiting_for_approval_says_nothing_was_tested_and_returns_2(self):
        status, out = self.report(FakeGitHub([make_run(conclusion="action_required")]))
        self.assertEqual(status, 2)
        self.assertIn("Nothing was tested", out)
        self.assertIn("approval", out)
        self.assertNotIn("Nothing is red", out)

    def test_a_run_still_going_or_cancelled_says_nothing_was_tested_and_returns_2(self):
        status, out = self.report(FakeGitHub([make_run(conclusion=None, status="in_progress")]))
        self.assertEqual(status, 2)
        self.assertIn("Nothing was tested", out)
        status, out = self.report(FakeGitHub([make_run(conclusion="cancelled")]))
        self.assertEqual(status, 2)
        self.assertIn("cancelled", out)
        status, out = self.report(FakeGitHub([make_run(conclusion="skipped")]))
        self.assertEqual(status, 2)
        self.assertIn("without a result", out)

    def test_a_green_run_still_says_nothing_is_red_and_returns_0(self):
        status, out = self.report(FakeGitHub([make_run(conclusion="success")]))
        self.assertEqual(status, 0)
        self.assertIn("Nothing is red", out)

    def test_a_cancelled_job_that_only_made_ci_ok_red_gives_ci_ok_s_reason(self):
        run = make_run()
        sha = run["head_sha"]
        run["pull_requests"] = [{"number": 123, "head": {"sha": sha}, "base": {"ref": "main"}}]
        jobs = {1: [{"id": 10, "name": "ci-ok", "status": "completed", "conclusion": "failure"},
                    {"id": 11, "name": "stack-tests", "status": "completed", "conclusion": "cancelled"}]}
        logs = {10: '## ci-ok\n\n**Not green.**\n\n- the job "stack-tests" was cancelled\n##[error]Process completed with exit code 1.\n'}
        gh = FakeGitHub([run], jobs=jobs, logs=logs, files={("pull", 123): []})
        status, out = self.report(gh)
        self.assertEqual(status, 1)
        self.assertIn("stack-tests", out)
        self.assertIn("cancelled", out)
        self.assertNotIn("every test that ran passed", out)

    def test_escape_codes_in_names_from_github_reach_no_terminal(self):
        run = make_run(name="ci\x1b[31mwrong", branch="feat")
        sha = run["head_sha"]
        run["pull_requests"] = [{"number": 123, "head": {"sha": sha}, "base": {"ref": "main"}}]
        jobs = {1: [{"id": 10, "name": "job\x1b[32mone", "status": "completed", "conclusion": "failure"}]}
        logs = {10: "ERROR: /r/BUILD:1:1: Checking the theorem of //x:y failed: (Exit 1)\n  error: fault\n"}
        gh = FakeGitHub([run], jobs=jobs, logs=logs, files={("pull", 123): [{"filename": "src/\x1b[31mfile.rt"}]})
        status, out = self.report(gh)
        self.assertEqual(status, 1)
        self.assertNotIn("\x1b", out)
        self.assertIn("wrong", out)
        self.assertIn("one", out)

    def test_printing_commands_in_a_report_does_not_import_the_checkouts_controls_py(self):
        run = make_run()
        sha = run["head_sha"]
        run["pull_requests"] = [{"number": 123, "head": {"sha": sha}, "base": {"ref": "main"}}]
        jobs = {1: [{"id": 10, "name": "Stack controls", "status": "completed", "conclusion": "failure"}]}
        logs = {10: "FAIL mail/src/smtp.rs: _ => Ok(()), -> some_test\n     errored: wanted only some_test to fail\n"}
        gh = FakeGitHub([run], jobs=jobs, logs=logs, files={("pull", 123): []})
        with mock.patch.object(red.importlib.util, "spec_from_file_location", side_effect=AssertionError("imported")):
            status, out = self.report(gh)
        self.assertEqual(status, 1)
        self.assertIn("stack/controls.py", out)

    def test_a_file_name_with_escape_codes_from_github_is_cleaned(self):
        run = make_run()
        sha = run["head_sha"]
        run["pull_requests"] = [{"number": 123, "head": {"sha": sha}, "base": {"ref": "main"}}]
        gh = FakeGitHub([run], files={("pull", 123): [{"filename": "src/\x1b[31mfile.rt"}]})
        number, files, target = red.change_of(gh, run)
        self.assertEqual((number, files, target), (123, ["src/file.rt"], "main"))


class WhoseFault(unittest.TestCase):
    def test_a_failure_other_changes_have_too_is_the_base(self):
        f = red.Failure("theorem", "//x:y", "rattle", ["error: fault"])
        others = {red.sign_of(f): [(123, "main")]}
        who, why = red.judge(f, [], others)
        self.assertEqual(who, "the base")
        self.assertIn("123", why)

    def test_another_branch_alone_does_not_make_it_the_base(self):
        f = red.Failure("theorem", "//x:y", "rattle", ["error: fault"])
        others = {red.sign_of(f): [(123, "feat-stacked-on-this")]}
        who, why = red.judge(f, [], others)
        self.assertEqual(who, "open")
        self.assertIn("no red run of main", why)

    def test_all_reasons_are_compared_and_too_long_never_matches(self):
        one = red.Failure("theorem", "//x:y", "rattle", ["error: fault"])
        two = red.Failure("theorem", "//x:y", "rattle", ["error: fault", "error: second goal"])
        self.assertNotEqual(red.sign_of(one), red.sign_of(two))
        long_one = red.Failure("theorem", "//x:y", "rattle", [f"{red.TOO_LONG} (12 KB): the command below shows them"])
        long_two = red.Failure("theorem", "//x:y", "rattle", [f"{red.TOO_LONG} (99 KB): the command below shows them"])
        self.assertIsNone(red.sign_of(long_one))
        self.assertIsNone(red.sign_of(long_two))

    def test_a_change_that_touches_the_named_file_is_open(self):
        f = red.Failure("test", "//compiler/cli/tests/recursion:rattle_test", "rattle",
                        ["error: fault", "   --> compiler/cli/tests/recursion/main.rt:2:2"])
        who, why = red.judge(f, ["compiler/cli/tests/recursion/main.rt"], {red.sign_of(f): [(1, "b")]})
        self.assertEqual(who, "open")

    def test_without_others_a_file_of_the_change_makes_it_the_change(self):
        f = red.Failure("test", "//x:y_test", "rattle", ["error: fault", "   --> stack/http/head.rs:1:1"])
        who, _ = red.judge(f, ["stack/http/head.rs"], None)
        self.assertEqual(who, "the change")

    def test_a_library_change_is_not_called_the_base_without_a_red_run_of_main(self):
        f = red.Failure("theorem", "//x:y", "rattle", ["error: fault"])
        others = {red.sign_of(f): [(5, "other")]}
        who, why = red.judge(f, ["rattle/library/std/src/x.rt"], others)
        self.assertTrue(who in ("open", "the change"), why)
        self.assertNotEqual(who, "the base")

    def test_the_same_verdict_for_several_failures_is_said_once(self):
        rows = red.group_verdicts([("the base", "runs 1"), ("the base", "runs 1"), ("the change", "it touches x")])
        self.assertEqual(rows, [["the base", "runs 1", 2], ["the change", "it touches x", 1]])


class Elsewhere(unittest.TestCase):
    def test_the_base_branch_is_asked_and_all_reasons_are_compared(self):
        run = {"id": 1, "workflow_id": 7, "head_sha": "a" * 40, "head_branch": "feat", "created_at": "2026-12-27T10:00:00Z"}
        main_run = {"id": 2, "head_sha": "b" * 40, "head_branch": "main", "created_at": "2026-12-27T09:00:00Z"}
        other = {"id": 3, "head_sha": "c" * 40, "head_branch": "other", "created_at": "2026-12-27T11:00:00Z"}
        jobs = {2: [{"id": 20, "name": "Rattle proofs, shard 2 of 16", "conclusion": "failure"}],
                3: [{"id": 30, "name": "Rattle proofs, shard 3 of 16", "conclusion": "failure"}]}
        logs = {20: "ERROR: /r/BUILD:1:1: Checking the theorem of //x:y failed: (Exit 1)\n  error: fault\n",
                30: "ERROR: /r/BUILD:1:1: Checking the theorem of //x:y failed: (Exit 1)\n  error: fault\n  error: second\n"}

        class GH:
            def get(self, path, what="such page"):
                if path.startswith("actions/workflows/7/runs"):
                    if "branch=main" in path:
                        return {"workflow_runs": [main_run]}
                    return {"workflow_runs": [main_run, other]}
                m = re.fullmatch(r"actions/runs/(\d+)/jobs\?.*", path)
                if m:
                    return {"jobs": jobs.get(int(m.group(1)), [])}
                raise AssertionError(path)

            def log(self, job_id):
                return logs.get(int(job_id))

        failure = red.Failure("theorem", "//x:y", "rattle", ["error: fault"], jobs=["Rattle proofs, shard 1 of 16"])
        with ThreadPoolExecutor(2) as pool:
            got = red.elsewhere(GH(), run, [failure], pool, base="main")
        self.assertEqual(got[red.sign_of(failure)], [(2, "main")])
        other_sign = red.sign_of(red.Failure("theorem", "//x:y", "rattle", ["error: fault", "error: second"]))
        self.assertIn(other_sign, got)
        self.assertNotIn("other", [branch for _, branch in got[red.sign_of(failure)]])

    def test_a_stacked_branch_is_not_the_base(self):
        run = {"id": 1, "workflow_id": 7, "head_sha": "a" * 40, "head_branch": "feat", "created_at": "2026-12-27T10:00:00Z"}
        stacked = {"id": 3, "head_sha": "c" * 40, "head_branch": "feat-stacked", "created_at": "2026-12-27T11:00:00Z"}
        jobs = {3: [{"id": 30, "name": "Rattle proofs, shard 3 of 16", "conclusion": "failure"}]}
        logs = {30: "ERROR: /r/BUILD:1:1: Checking the theorem of //x:y failed: (Exit 1)\n  error: fault\n"}

        class GH:
            def get(self, path, what="such page"):
                if path.startswith("actions/workflows/7/runs"):
                    return {"workflow_runs": [stacked] if "branch=main" not in path else []}
                m = re.fullmatch(r"actions/runs/(\d+)/jobs\?.*", path)
                if m:
                    return {"jobs": jobs.get(int(m.group(1)), [])}
                raise AssertionError(path)

            def log(self, job_id):
                return logs.get(int(job_id))

        failure = red.Failure("theorem", "//x:y", "rattle", ["error: fault"], jobs=["Rattle proofs, shard 1 of 16"])
        with ThreadPoolExecutor(2) as pool:
            got = red.elsewhere(GH(), run, [failure], pool, base="main")
        self.assertEqual(got, {red.sign_of(failure): [(3, "feat-stacked")]})
        self.assertEqual(red.judge(failure, [], got)[0], "open")

    def test_a_fork_s_own_main_is_not_the_base(self):
        # A pull request from a fork whose own branch is named `main` has that name too; its red run is
        # not a red run of the base, and judge must not call the failure the base's. A run of this
        # repository's own main, no pull request, is the base's.
        run = {"id": 1, "workflow_id": 7, "head_sha": "a" * 40, "head_branch": "feat", "created_at": "2026-12-27T10:00:00Z"}
        fork_main = {"id": 2, "head_sha": "b" * 40, "head_branch": "main", "event": "pull_request",
                     "head_repository": {"full_name": "someone/repo", "owner": {"login": "someone"}},
                     "created_at": "2026-12-27T09:00:00Z"}
        own_main = {"id": 3, "head_sha": "d" * 40, "head_branch": "main", "event": "push",
                    "head_repository": {"full_name": "owner/repo", "owner": {"login": "owner"}},
                    "created_at": "2026-12-27T08:00:00Z"}
        jobs = {2: [{"id": 20, "name": "Rattle proofs, shard 2 of 16", "conclusion": "failure"}],
                3: [{"id": 30, "name": "Rattle proofs, shard 3 of 16", "conclusion": "failure"}]}
        logs = {20: "ERROR: /r/BUILD:1:1: Checking the theorem of //x:y failed: (Exit 1)\n  error: fault\n",
                30: "ERROR: /r/BUILD:1:1: Checking the theorem of //x:y failed: (Exit 1)\n  error: fault\n"}

        class GH:
            repo = "owner/repo"

            def get(self, path, what="such page"):
                if path.startswith("actions/workflows/7/runs"):
                    return {"workflow_runs": [fork_main, own_main]}
                m = re.fullmatch(r"actions/runs/(\d+)/jobs\?.*", path)
                if m:
                    return {"jobs": jobs.get(int(m.group(1)), [])}
                raise AssertionError(path)

            def log(self, job_id):
                return logs.get(int(job_id))

        failure = red.Failure("theorem", "//x:y", "rattle", ["error: fault"], jobs=["Rattle proofs, shard 1 of 16"])
        with ThreadPoolExecutor(2) as pool:
            got = red.elsewhere(GH(), run, [failure], pool, base="main")
        self.assertEqual(got[red.sign_of(failure)], [(3, "main"), (2, "someone/main")])
        self.assertEqual(red.judge(failure, [], got)[0], "the base")
        # Without the run of the base's own main, the fork's red run does not make it the base's.
        only_fork = {red.sign_of(failure): [(2, "someone/main")]}
        self.assertEqual(red.judge(failure, [], only_fork)[0], "open")

    def test_a_too_long_failure_is_not_compared(self):
        run = {"id": 1, "workflow_id": 7, "head_sha": "a" * 40, "head_branch": "feat", "created_at": "2026-12-27T10:00:00Z"}
        main_run = {"id": 2, "head_sha": "b" * 40, "head_branch": "main", "created_at": "2026-12-27T09:00:00Z"}
        jobs = {2: [{"id": 20, "name": "Rattle proofs, shard 2 of 16", "conclusion": "failure"}]}
        logs = {20: "ERROR: /r/BUILD:1:1: Checking the theorem of //x:y failed: (Exit 1)\n"
                    "stderr (/tmp/x) 1234 exceeds maximum size of --experimental_ui_max_stdouterr_bytes\n"}

        class GH:
            def get(self, path, what="such page"):
                if path.startswith("actions/workflows/7/runs"):
                    return {"workflow_runs": [main_run] if "branch=main" not in path else [main_run]}
                m = re.fullmatch(r"actions/runs/(\d+)/jobs\?.*", path)
                if m:
                    return {"jobs": jobs.get(int(m.group(1)), [])}
                raise AssertionError(path)

            def log(self, job_id):
                return logs.get(int(job_id))

        failure = red.Failure("theorem", "//x:y", "rattle", [f"{red.TOO_LONG} (1 KB): the command below shows them"],
                              jobs=["Rattle proofs, shard 1 of 16"])
        with ThreadPoolExecutor(2) as pool:
            got = red.elsewhere(GH(), run, [failure], pool, base="main")
        self.assertEqual(got, {})


class Compiler(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="red-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "rattle/build").mkdir(parents=True)
        self.target = self.root / "rattle/build/rattle"
        self.note = self.root / "rattle/build/rattle.red.json"

    def patch_inputs(self, changed):
        now = mock.patch.object(red, "inputs_now", return_value="now")
        edited = mock.patch.object(red, "edited_since", return_value=changed)
        now.start()
        edited.start()
        self.addCleanup(now.stop)
        self.addCleanup(edited.stop)

    def test_changed_compiler_sources_never_use_main_s_compiler(self):
        self.patch_inputs(["rattle/library/std/src/x.rt"])
        calls = []
        with self.assertRaises(red.Stop):
            red.prepare_compiler(self.root, "base", False, call=lambda argv, cwd=None: calls.append(argv) or 0)
        self.assertEqual(calls, [])
        inputs, sentence = red.compiler_note(self.root, ["rattle/library/std/src/x.rt"])
        self.assertEqual(inputs, ["rattle/library/std/src/x.rt"])
        self.assertNotIn("main's finished one is right", sentence)
        words = red.compiler_commands(self.root, "base", inputs)
        self.assertTrue(any("bootstrap.sh" in w for w in words), words)
        self.assertFalse(len(words) == 1 and "fetch-main" in words[0], words)

    def test_a_foreign_compiler_is_never_overwritten(self):
        self.target.write_text("foreign", encoding="utf-8")
        (self.root / red.QUICK_BUILD).parent.mkdir(parents=True, exist_ok=True)
        (self.root / red.QUICK_BUILD).write_text("pass\n", encoding="utf-8")
        self.patch_inputs(["rattle/library/std/src/x.rt"])
        calls = []
        with self.assertRaises(red.Stop):
            red.prepare_compiler(self.root, "base", False, call=lambda argv, cwd=None: calls.append(argv) or 0)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "foreign")
        self.assertEqual(calls, [])

    def test_a_compiler_the_user_built_is_not_deleted_when_the_flag_is_missing(self):
        self.target.write_text("mine", encoding="utf-8")
        digest = red.compiler.sha256_of(self.target)
        self.note.write_text(json.dumps({"inputs": "old", "sha256": digest, "what": "your own", "by": "user"}), encoding="utf-8")
        self.patch_inputs(["rattle/library/std/src/x.rt"])
        calls = []
        with self.assertRaises(red.Stop):
            red.prepare_compiler(self.root, "base", False, call=lambda argv, cwd=None: calls.append(argv) or 0)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "mine")
        self.assertEqual(calls, [])

    def test_an_older_note_without_by_is_treated_like_a_user_s_compiler(self):
        self.target.write_text("mine", encoding="utf-8")
        digest = red.compiler.sha256_of(self.target)
        self.note.write_text(json.dumps({"inputs": "old", "sha256": digest, "what": "your own"}), encoding="utf-8")
        self.patch_inputs(["rattle/library/std/src/x.rt"])
        with self.assertRaises(red.Stop):
            red.prepare_compiler(self.root, "base", False, call=lambda argv, cwd=None: 0)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "mine")

    def test_own_compiler_is_recorded_as_the_user_s_and_kept(self):
        self.target.write_text("mine", encoding="utf-8")
        self.patch_inputs([])
        red.prepare_compiler(self.root, "base", True, call=lambda argv, cwd=None: 0)
        self.assertEqual(json.loads(self.note.read_text(encoding="utf-8"))["by"], "user")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "mine")

    def test_changed_sources_build_with_the_quick_build_and_copied(self):
        (self.root / red.QUICK_BUILD).parent.mkdir(parents=True, exist_ok=True)
        (self.root / red.QUICK_BUILD).write_text("pass\n", encoding="utf-8")
        self.patch_inputs(["rattle/library/std/src/x.rt"])
        calls = []

        def call(argv, cwd=None):
            calls.append(argv)
            built = self.root / f"rattle/build/incremental/{red.QUICK_LEVEL}/rattle"
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_text("built", encoding="utf-8")
            return 0

        red.prepare_compiler(self.root, "base", False, call=call)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], sys.executable)
        self.assertEqual(calls[0][1], red.QUICK_BUILD)
        self.assertNotIn("fetch-main", calls[0])
        self.assertEqual(self.target.read_text(encoding="utf-8"), "built")
        self.assertEqual(json.loads(self.note.read_text(encoding="utf-8"))["by"], "script")

    def test_unchanged_sources_fetch_main_s_compiler(self):
        self.patch_inputs([])
        calls = []

        def call(argv, cwd=None):
            calls.append(argv)
            self.target.write_text("main", encoding="utf-8")
            return 0

        red.prepare_compiler(self.root, "base", False, call=call)
        self.assertEqual(calls[0][1:3], ["tools/ci/compiler.py", "fetch-main"])
        self.assertEqual(self.target.read_text(encoding="utf-8"), "main")
        self.assertEqual(json.loads(self.note.read_text(encoding="utf-8"))["by"], "script")

    def test_a_compiler_this_script_put_there_is_replaced_for_other_sources(self):
        self.target.write_text("old", encoding="utf-8")
        digest = red.compiler.sha256_of(self.target)
        self.note.write_text(json.dumps({"inputs": "old", "sha256": digest, "what": "old", "by": "script"}), encoding="utf-8")
        (self.root / red.QUICK_BUILD).parent.mkdir(parents=True, exist_ok=True)
        (self.root / red.QUICK_BUILD).write_text("pass\n", encoding="utf-8")
        self.patch_inputs(["rattle/library/std/src/x.rt"])

        def call(argv, cwd=None):
            built = self.root / f"rattle/build/incremental/{red.QUICK_LEVEL}/rattle"
            built.parent.mkdir(parents=True, exist_ok=True)
            built.write_text("new", encoding="utf-8")
            return 0

        red.prepare_compiler(self.root, "base", False, call=call)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "new")


class Repeat(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="red-repeat-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / ".git").mkdir()

    def test_a_dev_run_says_it_was_only_a_trial(self):
        state = {"run": 1, "sha": None, "base": None,
                 "left": [asdict(red.Failure("test", "//x:y_test", "rattle", ["error: fault"]))]}
        command = red.Command(".", [sys.executable, "-c", "pass"], ["//x:y_test"], trial=True)
        buf = io.StringIO()
        with mock.patch.object(red, "commands", return_value=[command]), \
                mock.patch.object(red, "finish", return_value=0), redirect_stdout(buf):
            status = red.repeat(self.root, state, False, call=lambda argv, cwd=None: 0)
        self.assertEqual(status, 0)
        self.assertIn("trial", buf.getvalue())
        self.assertIn(".dev", buf.getvalue())

    def test_a_failure_that_repeats_is_kept_for_again(self):
        state = {"run": 1, "sha": None, "base": None,
                 "left": [asdict(red.Failure("test", "//x:y_test", "rattle", ["error: fault"]))]}
        command = red.Command(".", [sys.executable, "-c", "pass"], ["//x:y_test"])
        buf = io.StringIO()
        with mock.patch.object(red, "commands", return_value=[command]), \
                mock.patch.object(red, "finish", side_effect=AssertionError("must not finish")), redirect_stdout(buf):
            status = red.repeat(self.root, state, False, call=lambda argv, cwd=None: 1)
        self.assertEqual(status, 1)
        self.assertIn("still fail", buf.getvalue())
        kept = json.loads((self.root / ".git/red.json").read_text(encoding="utf-8"))
        self.assertEqual([f["name"] for f in kept["left"]], ["//x:y_test"])

    def test_a_proof_that_was_not_repeated_never_counts_as_passed(self):
        # Another failure of the same crate passes: its name alone must not settle the step that nothing repeated.
        (self.root / "rattle/a").mkdir(parents=True)
        (self.root / "rattle/a/BUILD.bazel").write_text('rattle_library(\n    name = "late",\n    proves_on_build = False,\n)\n', encoding="utf-8")
        both = [red.Failure(kind, "//a:late", "rattle", ["error: fault"]) for kind in ("typing", "build")]
        state = {"run": 1, "sha": None, "base": None, "left": [asdict(f) for f in both]}
        command = red.Command(".", [sys.executable, "-c", "pass"], ["//a:late"])
        buf = io.StringIO()
        with mock.patch.object(red, "commands", return_value=[command]), \
                mock.patch.object(red, "finish", side_effect=AssertionError("must not finish")), redirect_stdout(buf):
            status = red.repeat(self.root, state, False, call=lambda argv, cwd=None: 0)
        self.assertEqual(status, 1)
        self.assertIn("Not repeated here", buf.getvalue())
        self.assertNotIn("still fail", buf.getvalue())
        kept = json.loads((self.root / ".git/red.json").read_text(encoding="utf-8"))
        self.assertEqual([f["kind"] for f in kept["left"]], ["typing"])

    def test_shared_command_passes_only_if_the_command_passes_for_both_failures(self):
        first = asdict(red.Failure("python", "test_dup_one.T.x", "tests-ci", ["error: one"]))
        second = asdict(red.Failure("python", "test_dup_two.T.y", "tests-ci", ["error: two"]))
        state = {"run": 1, "sha": None, "base": None, "left": [first, second]}
        command = red.Command(".", [sys.executable, "-c", "pass"], ["test_dup_one.T.x", "test_dup_two.T.y"])
        with mock.patch.object(red, "commands", return_value=[command]), \
                mock.patch.object(red, "finish", return_value=0), redirect_stdout(io.StringIO()):
            status = red.repeat(self.root, state, False, call=lambda argv, cwd=None: 0)
        self.assertEqual(status, 0)


class Show(unittest.TestCase):
    def test_escape_codes_in_every_printed_field_are_cleaned(self):
        got = red.Reading(
            [red.Failure("test", "//x:y", "rattle", ["error: \x1b[31mred"], jobs=["\x1b[32mjob"])],
            {"//f\x1b[31m": "because\x1b[0m"}, ["//u\x1b[31m"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            red.show(got)
        self.assertNotIn("\x1b", buf.getvalue())
        self.assertIn("red", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
