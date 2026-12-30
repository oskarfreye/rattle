# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""manual_tests.py: a `manual` test that nothing runs has to have a line with its reason."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manual_tests as M  # noqa: E402

LISTED = "# a comment\n//tests/a:one_test | needs a loopback | run\n//tests/b:two_test | records a gotcha | red\n"


def tree(text):
    root = tempfile.mkdtemp()
    (Path(root) / "tests").mkdir()
    (Path(root) / M.LIST).write_text(text, encoding="utf-8")
    return root


# A list of exceptions of these tests' own: the real one may be empty.
LEFT_OUT = {"//tests/c:too_large": "why"}


def answers(*labels, unproved=(), left_out=tuple(LEFT_OUT), built=M.READ_IN_PART):
    said = {M.UNPROVED: {*unproved, *left_out}, M.reach.UNTESTED_CRATES: set(built)}
    return lambda expr, cwd, bazel="bazel": said.get(expr, set(labels))


class ManualTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(M.reach, "LEFT_OUT", LEFT_OUT)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_list_that_agrees_with_bazel_is_quiet(self):
        self.assertEqual(M.check(tree(LISTED), answers("//tests/a:one_test", "//tests/b:two_test")), [])

    def test_a_proved_crate_that_the_whole_run_does_not_build_is_named(self):
        got = M.check(tree(LISTED), answers("//tests/a:one_test", "//tests/b:two_test", unproved=["//tests/c:crate"]))
        self.assertEqual(len(got), 1)
        self.assertIn("//tests/c:crate", got[0])
        self.assertIn("nothing proves it", got[0])

    def test_a_crate_left_out_by_name_that_is_built_again_is_named(self):
        got = M.check(tree(LISTED), answers("//tests/a:one_test", "//tests/b:two_test", left_out=[]))
        self.assertEqual(len(got), 1)
        self.assertIn("//tests/c:too_large", got[0])
        self.assertIn("take it out", got[0])

    def test_a_crate_that_only_an_errors_test_names_and_is_not_built_itself_is_named(self):
        got = M.check(tree(LISTED), answers("//tests/a:one_test", "//tests/b:two_test", built=[]))
        self.assertEqual(len(got), len(M.READ_IN_PART))
        self.assertIn(M.READ_IN_PART[0], got[0])

    def test_a_new_manual_test_with_no_line_is_named(self):
        got = M.check(tree(LISTED), answers("//tests/a:one_test", "//tests/b:two_test", "//tests/c:new_test"))
        self.assertEqual(len(got), 1)
        self.assertIn("//tests/c:new_test", got[0])
        self.assertIn("gives no reason", got[0])

    def test_a_line_for_a_target_that_left_is_named(self):
        got = M.check(tree(LISTED), answers("//tests/a:one_test"))
        self.assertEqual(len(got), 1)
        self.assertIn("//tests/b:two_test", got[0])
        self.assertIn("take the line out", got[0])

    def test_an_empty_answer_is_a_broken_query_not_a_clean_tree(self):
        got = M.check(tree(LISTED), answers())
        self.assertTrue(any("query is broken" in p for p in got))

    def test_a_line_without_a_reason_or_a_word_is_an_error_never_skipped(self):
        for bad in ("//tests/a:one_test |  | run\n", "//tests/a:one_test | why | maybe\n", "//tests/a:one_test\n", "tests/a:one_test | why | run\n"):
            got = M.check(tree(bad), answers("//tests/a:one_test"))
            self.assertTrue(any("want `//label" in p for p in got), bad)

    def test_a_label_listed_twice_is_an_error(self):
        got = M.check(tree(LISTED + "//tests/a:one_test | again | run\n"), answers("//tests/a:one_test", "//tests/b:two_test"))
        self.assertTrue(any("listed twice" in p for p in got))

    def test_part_of_an_answer_about_proofs_is_an_error_and_of_the_list_of_manual_tests_it_is_read(self):
        part = M.subprocess.CompletedProcess([], 3, "//a:x\n", "ERROR: a package did not load")
        with mock.patch.object(M.subprocess, "run", return_value=part):
            for query in (M.UNPROVED, M.reach.UNTESTED_CRATES):
                with self.assertRaises(RuntimeError):
                    M.bazel_query(query, ".")
            self.assertEqual(M.bazel_query(M.QUERY, "."), {"//a:x"})

    def test_the_query_leaves_out_what_the_whole_run_already_reaches(self):
        self.assertIn("except tests(//compiler:proved + //compiler:verdicts)", M.QUERY)
        self.assertIn('deps(//compiler:proved + //compiler:verdicts)', M.QUERY)


def rule(name, kind, *attrs):
    return json.dumps({"rule": {"name": name, "ruleClass": kind, "attribute": attrs}})


def choice(*keys):
    return {"name": "data", "type": "SELECTOR_LIST",
            "selectorList": {"elements": [{"entries": [{"label": k, "stringListValue": ["//pkg:lib"]} for k in keys]}]}}


class SelectKeys(unittest.TestCase):
    def test_settings_can_follow_their_uses_and_values_are_not_keys(self):
        cpu = "@platforms//cpu:aarch64"
        setting = "//pkg:arm"
        data = choice(setting, "//conditions:default")
        data["selectorList"]["elements"][0]["entries"][0]["stringListValue"] = [cpu]
        values = {"name": "constraint_values", "type": "LABEL_LIST", "stringListValue": [cpu]}
        self.assertEqual(M.select_problems([rule("//pkg:app", "filegroup", data), rule(setting, "config_setting", values)]), [])

    def test_a_constraint_in_a_later_select_names_the_target_and_attribute(self):
        data = choice("//conditions:default")
        data["selectorList"]["elements"] += choice("//conditions:default", "@platforms//cpu:aarch64")["selectorList"]["elements"]
        problems = M.select_problems([rule("//pkg:upload", "sh_test", data)])
        self.assertEqual(len(problems), 1)
        for word in ("//pkg:upload", "data", "@platforms//cpu:aarch64", "config_setting"):
            self.assertIn(word, problems[0])

    def test_a_local_constraint_is_not_a_setting(self):
        key = "//pkg:wide"
        rows = [rule(key, "constraint_value"), rule("//pkg:width", "alias", choice(key))]
        self.assertEqual(len(M.select_problems(rows)), 1)

    def test_the_command_fails_even_when_the_manual_list_is_right(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        def query(*args, **kwargs):
            data = choice("@platforms//cpu:aarch64")
            kwargs["stdout"].write(rule("//pkg:app", "filegroup", data).encode())
            return M.subprocess.CompletedProcess([], 0, stderr="")

        out = io.StringIO()
        with patch.object(M, "check", return_value=[]), patch.object(M.subprocess, "run", query), redirect_stdout(out):
            self.assertEqual(M.main(["check"]), 1)
        self.assertIn("//pkg:app", out.getvalue())

    def test_an_empty_or_partial_query_does_not_clear_the_check(self):
        from unittest.mock import patch

        with self.assertRaisesRegex(RuntimeError, "no rules"):
            M.select_problems([])

        def partial(*args, **kwargs):
            kwargs["stdout"].write(rule("//pkg:x", "filegroup").encode())
            return M.subprocess.CompletedProcess([], 3, stderr="could not load package")

        with patch.object(M.subprocess, "run", partial), self.assertRaisesRegex(RuntimeError, "exit 3"):
            M.check_selects(".", "bazel")


if __name__ == "__main__":
    unittest.main()
