# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of prove_package.py: which answers of `prove` it takes, that it fails when any of the cases is answered
differently, and what it takes from a release. A stand-in `cargo-rattle` plays the package; the real one is the job's."""
import contextlib
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prove_package as pp  # noqa: E402

LIB = "pub fn double(x: u8) -> u8\n    requires { x < 128 }\n    " + pp.CONTRACT + "\n{\n    x + x\n}\n"
TACTIC = "-- Turns on the default tactic.\npub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n"

KIT_FILE = "prebuilt/library/core/core.rti"
UNREAD = "prebuilt/library/core/core.theorem"


def line(reason, **fields):
    return json.dumps({"reason": reason, "version": 1, **fields}) + "\n"


def end(verdict, status, goals=0, errors=0, message=None):
    return line("prove-finished", verdict=verdict, exit_status=status, goals=goals, errors=errors, message=message)


def goal(name="returns", status="refused", declaration="double"):
    return line("goal", declaration=declaration, name=name, status=status)


def error(message="this hole needs `double-ensures-as-written {\U0001d4c1} record {}`", file="proofs/Lib.antt", severity="error"):
    return line("error", severity=severity, message=message, file=file)


# What `prove --message-format json` of the package of preview 4 printed for each case, without the fields that are not read.
PROVED = end("proved", 0)
FALSE = goal() + end("refused", 101, goals=1)
HOLE = error() + end("refused", 101, errors=1)
BYTE = end("failed", 1, message=f"cargo-rattle: {KIT_FILE} differs from the proof kit's hash: unpack the package again")
MISSING = end("failed", 1, message=f"cargo-rattle: {KIT_FILE} is missing from the proof kit: unpack the package again")
STEP = "     Running `/p/rattle theorem --crate-name hello --interface /p/prove/prebuilt/library/core/core.rti src/lib.rt`\n"

STAND_IN = r'''#!/usr/bin/env python3
import hashlib, json, os, sys, time
from pathlib import Path
assert os.environ["PATH"] == "/usr/bin:/bin" and not list(Path(os.environ["HOME"]).iterdir()), os.environ
here = Path(__file__).resolve().parent
mode = (here / "mode.txt").read_text().strip()
A = json.loads((here / "answers.json").read_text(encoding="utf-8"))
args = sys.argv[1:]
if args[0] == "new":
    folder = Path(args[1])
    (folder / "src").mkdir(parents=True)
    (folder / "proofs").mkdir()
    (folder / "src/lib.rt").write_text(A["lib"], encoding="utf-8")
    (folder / "proofs/Lib.antt").write_text(A["tactic"], encoding="utf-8")
    sys.exit(0)
assert args == ["prove", "--verbose", "--message-format", "json"], args

def answer(name, status):
    print(A[name], end="")
    sys.exit(status)

def step():
    print("     Running `%s/rattle interface --output x`" % here, file=sys.stderr)
    if mode != "names-no-file":
        print("     Running `%s/rattle theorem --logic-hashes %s/prove/logic.hashes --checked-logic %s/prove/prebuilt/checked_logic --interface %s/prove/%s src/lib.rt`"
              % (here, here, here, here, A["kit_file"]), file=sys.stderr)

if mode == "hangs":
    time.sleep(60)
if mode == "steps-before-the-kit":
    step()
if mode != "never-checks-the-kit":
    for name, (size, digest) in json.loads((here / "prove/KIT.json").read_text())["files"].items():
        file = here / "prove" / name
        if mode == "checks-only-sizes" and file.is_file() and file.stat().st_size == size:
            continue
        if not file.is_file():
            answer("missing", 1)
        if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            answer("byte", 1)
step()
lib = Path("src/lib.rt")
last = Path("target/last")
if mode == "keeps-the-answer-of-a-newer-file" and last.exists() and lib.stat().st_mtime_ns <= int(last.read_text()):
    answer("proved", 0)
false = "x + x + 1" in lib.read_text(encoding="utf-8")
hole = "= ?" in Path("proofs/Lib.antt").read_text(encoding="utf-8")
if mode == "keeps-a-refusal" and Path("target/refused").exists():
    answer("false", 101)
last.parent.mkdir(exist_ok=True)
if false:
    Path("target/refused").write_text("")
    if mode == "accepts-false" or (mode == "accepts-false-in-a-new-folder" and not last.exists()):
        answer("proved", 0)
    if mode == "false-answers-as-hole":
        answer("hole", 101)
    answer("false", 1 if mode == "wrong-status" else 101)
if hole:
    answer("proved", 0) if mode == "accepts-hole" else answer("hole", 101)
if mode == "refuses-true":
    answer("false", 101)
last.write_text(str(lib.stat().st_mtime_ns))
answer("proved", 0)
'''


def package(folder, mode):
    folder = Path(tempfile.mkdtemp(dir=folder)).resolve() / "rattle-x86_64-linux"
    files = {"logic.hashes": b"hashes\n", KIT_FILE: b"the interface of core", UNREAD: b"the theorem of core"}
    for name, data in files.items():
        (folder / "prove" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "prove" / name).write_bytes(data)
    listed = {name: [len(data), hashlib.sha256(data).hexdigest()] for name, data in files.items()}
    (folder / "prove/KIT.json").write_text(json.dumps({"files": listed}))
    (folder / "rattle").write_bytes(b"\x7fELF")
    (folder / "cargo-rattle").write_text(STAND_IN, encoding="utf-8")
    (folder / "mode.txt").write_text(mode)
    (folder / "answers.json").write_text(json.dumps({
        "proved": PROVED, "false": FALSE, "hole": HOLE, "byte": BYTE, "missing": MISSING, "lib": LIB, "tactic": TACTIC,
        "kit_file": KIT_FILE}), encoding="utf-8")
    return folder


def run(folder, *argv):
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["prove_package.py", "run", str(folder), *argv]), contextlib.redirect_stdout(out):
        try:
            code = pp.main()
        except OSError as e:
            raise AssertionError(f"the check stopped: {e}") from e
    return code, out.getvalue()


def failed(out):
    return [text.split()[1].rstrip(":") for text in out.splitlines() if text.startswith("FAILED")]


class Judge(unittest.TestCase):
    def test_the_answers_of_a_package_of_preview_4_are_taken(self):
        self.assertEqual(pp.judge("proved", 0, PROVED, STEP), [])
        self.assertEqual(pp.judge("false", 101, FALSE, STEP), [])
        self.assertEqual(pp.judge("again", 0, PROVED, STEP), [])
        self.assertEqual(pp.judge("new", 101, FALSE, STEP), [])
        self.assertEqual(pp.judge("hole", 101, HOLE, STEP), [])
        self.assertEqual(pp.judge("byte", 1, BYTE, "", KIT_FILE), [])
        self.assertEqual(pp.judge("missing", 1, MISSING, "", KIT_FILE), [])

    def test_a_line_of_another_version_is_a_problem(self):
        for version in (2, None, "1", True, 1.0):
            with self.subTest(version=version):
                out = PROVED.replace('"version": 1', f'"version": {json.dumps(version)}')
                self.assertEqual(pp.judge("proved", 0, out, STEP),
                                 [f"line 1 of the output has version {version!r}, and this script knows 1"])

    def test_a_line_that_is_no_json_object_is_a_problem(self):
        for text in ("Proved `hello`\n", "[]\n", "\n"):
            with self.subTest(text=text):
                self.assertIn("is no JSON object", pp.judge("proved", 0, text + PROVED, STEP)[0])

    def test_an_answer_that_was_cut_off_or_ends_twice_is_a_problem(self):
        for out in ("", goal(), PROVED + PROVED, PROVED + goal()):
            with self.subTest(out=out):
                self.assertEqual(pp.judge("proved", 0, out, STEP), ["the output does not end with its one `prove-finished` line"])

    def test_another_verdict_is_a_problem(self):
        for verdict in ("proved", "timed_out", "failed", "unknown", None):
            with self.subTest(verdict=verdict):
                self.assertEqual(pp.judge("false", 101, goal() + end(verdict, 101, goals=1), STEP), [f"the verdict is {verdict!r}, not 'refused'"])

    def test_another_exit_status_is_a_problem(self):
        self.assertEqual(pp.judge("false", 102, goal() + end("refused", 102, goals=1), STEP), ["the exit status is 102, not 101"])
        self.assertEqual(pp.judge("proved", 1, end("proved", 1), STEP), ["the exit status is 1, not 0"])

    def test_a_last_line_with_another_exit_status_than_the_real_one_is_a_problem(self):
        self.assertEqual(pp.judge("proved", 0, end("proved", 101), STEP), ["the last line says exit status 101, and it was 0"])

    def test_a_goal_that_is_not_the_one_of_the_false_contract_is_a_problem(self):
        for goals in ("", goal(name="requires"), goal(declaration="tests-doubles"), goal(status="timed_out"), goal(status="open"), goal() + goal()):
            with self.subTest(goals=goals):
                self.assertIn("the open goals are", "".join(pp.judge("false", 101, goals + end("refused", 101), STEP)))

    def test_a_refusal_whose_text_says_proved_is_a_problem(self):
        self.assertEqual(pp.judge("false", 101, FALSE, STEP + "      Proved `hello` (5 steps, 2.5s)\n"), ["the text for a person says `Proved`"])

    def test_a_goal_in_a_package_that_is_proved_is_a_problem(self):
        self.assertIn("the open goals are", "".join(pp.judge("proved", 0, goal() + PROVED, STEP)))

    def test_an_error_that_is_not_the_hole_is_a_problem(self):
        for errors in ("", error(message="a name is not known"), error(file="src/lib.rt"), error() + error()):
            with self.subTest(errors=errors):
                self.assertIn("is not the one error", "".join(pp.judge("hole", 101, errors + end("refused", 101), STEP)))

    def test_an_error_beside_the_goal_is_a_problem_and_a_warning_is_none(self):
        self.assertIn("there are errors", "".join(pp.judge("false", 101, error() + FALSE, STEP)))
        self.assertEqual(pp.judge("false", 101, error(severity="warning") + FALSE, STEP), [])

    def test_a_failure_that_does_not_say_what_is_wrong_with_the_damaged_file_is_a_problem(self):
        for case, out in (("byte", MISSING), ("missing", BYTE), ("byte", end("failed", 1, message="no memory")), ("byte", end("failed", 1)),
                          ("byte", BYTE.replace(KIT_FILE, UNREAD))):
            with self.subTest(case=case, out=out):
                self.assertIn(f"the message does not say that {KIT_FILE} ", "".join(pp.judge(case, 1, out, "", KIT_FILE)))

    def test_a_last_line_that_counts_other_goals_or_errors_is_a_problem(self):
        self.assertIn("the last line counts 1 goals and 0 errors", "".join(pp.judge("proved", 0, end("proved", 0, goals=1), STEP)))
        self.assertIn("the last line counts 0 goals and 2 errors", "".join(pp.judge("proved", 0, end("proved", 0, errors=2), STEP)))

    def test_a_number_of_the_last_line_that_is_no_whole_number_is_a_problem(self):
        for out in (end("proved", False), end("proved", 0.0), end("proved", 0, goals=False), end("proved", 0, errors=0.0)):
            with self.subTest(out=out):
                self.assertEqual(len(pp.judge("proved", 0, out, STEP)), 1)
        self.assertIn("counts '0' goals and 0 errors", pp.judge("proved", 0, end("proved", 0, goals="0"), STEP)[0])

    def test_a_proof_that_rests_on_more_than_the_package_is_a_problem(self):
        for key in ("axioms", "assumed", "taken"):
            with self.subTest(key=key):
                out = line("prove-finished", verdict="proved", exit_status=0, goals=0, errors=0, message=None, **{key: ["x"]})
                self.assertEqual(pp.judge("proved", 0, out, STEP), [f"the answer rests on more than the package: ['{key}']"])

    def test_a_step_that_ran_with_a_damaged_kit_is_a_problem(self):
        self.assertEqual(pp.judge("byte", 1, BYTE, STEP, KIT_FILE), ["a step ran before the damage was found"])


class Run(unittest.TestCase):
    CASES = ["proved", "false", "again", "new", "hole", "byte", "missing"]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def go(self, mode, *argv):
        return run(package(self.tmp.name, mode), *argv)

    def test_a_package_that_does_what_it_should_passes(self):
        code, out = self.go("honest")
        self.assertEqual(code, 0, out)
        self.assertEqual([text.split()[1].rstrip(":") for text in out.splitlines()], self.CASES)
        self.assertEqual(failed(out), [])

    def test_each_planted_fault_fails_the_check_and_names_its_case(self):
        plants = {"true-refused": "proved", "false-accepted": "false", "again-refused": "again", "new-accepted": "new", "hole-closed": "hole",
                  "byte-kept": "byte", "file-kept": "missing"}
        self.assertEqual(list(plants), list(pp.PLANTS))
        for plant, case in plants.items():
            with self.subTest(plant=plant):
                code, out = self.go("honest", "--plant", plant)
                self.assertEqual((code, failed(out)), (1, [case]), out)

    def test_each_fault_of_a_package_fails_the_cases_that_show_it(self):
        for mode, cases in {
            "accepts-false": ["false", "new"],
            "accepts-false-in-a-new-folder": ["new"],
            "accepts-hole": ["hole"],
            "refuses-true": ["proved", "again"],
            "wrong-status": ["false", "new"],
            "false-answers-as-hole": ["false", "new"],
            "keeps-the-answer-of-a-newer-file": ["false"],
            "keeps-a-refusal": ["again"],
            "never-checks-the-kit": ["byte", "missing"],
            "checks-only-sizes": ["byte"],
            "steps-before-the-kit": ["byte", "missing"],
        }.items():
            with self.subTest(mode=mode):
                code, out = self.go(mode)
                self.assertEqual((code, failed(out)), (1, cases), out)

    def test_the_damaged_file_is_one_that_the_proof_was_given_and_the_output_names_it(self):
        _, out = self.go("honest")
        self.assertIn(f"byte 10 of {KIT_FILE} is changed", out)
        self.assertIn(f"{KIT_FILE} is taken away", out)
        self.assertNotIn(UNREAD, out)

    def test_with_no_file_to_damage_the_other_answers_are_still_printed(self):
        code, out = self.go("names-no-file")
        self.assertEqual((code, failed(out)), (1, ["byte", "missing"]), out)
        self.assertIn("not run: the first proof names no result", out)

    def test_a_package_whose_own_kit_is_damaged_fails_and_the_output_says_why(self):
        folder = package(self.tmp.name, "honest")
        (folder / "prove" / UNREAD).unlink()
        code, out = run(folder)
        self.assertEqual((code, failed(out)), (1, self.CASES), out)
        self.assertIn("is missing from the proof kit", out)

    def test_no_answer_in_time_is_a_problem_and_no_crash(self):
        home = Path(self.tmp.name) / "home"
        home.mkdir()
        with mock.patch.object(pp, "SECONDS", 1):
            status, out, err, _ = pp.cargo(package(self.tmp.name, "hangs"), home, pp.clean_env(home), "prove", "--verbose", "--message-format", "json")
        self.assertEqual((status, out, err), (None, "", "no answer within 1 s"))
        self.assertTrue(pp.judge("proved", status, out, err))

    def test_a_package_in_a_folder_with_a_space_in_its_name_passes(self):
        folder = Path(self.tmp.name) / "with a space"
        folder.mkdir()
        code, out = run(package(folder, "honest"))
        self.assertEqual((code, failed(out)), (0, []), out)

    def test_the_package_itself_is_not_changed(self):
        for name, broken in (("hard links", None), ("copies", OSError("another file system"))):
            with self.subTest(name):
                folder = package(self.tmp.name, "honest")
                self.addCleanup(lambda: [p.chmod(0o755) for p in (folder, *folder.rglob("*")) if p.is_dir()])
                for p in sorted(folder.rglob("*"), reverse=True):  # as a package that is mounted read-only
                    p.chmod(0o555 if p.is_dir() else 0o444)
                folder.chmod(0o555)
                before = {p: (p.read_bytes(), p.stat().st_mode) for p in folder.rglob("*") if p.is_file()}
                with mock.patch.object(pp.os, "link", side_effect=broken, wraps=None if broken else os.link):
                    self.assertEqual(run(folder)[0], 0)
                self.assertEqual({p: (p.read_bytes(), p.stat().st_mode) for p in folder.rglob("*") if p.is_file()}, before)

    def test_a_changed_byte_keeps_the_size_and_the_time_of_the_file(self):
        folder, copy = package(self.tmp.name, "honest"), package(self.tmp.name, "honest")
        os.utime(folder / "prove" / KIT_FILE, ns=(10**18, 10**18))
        pp.damage(folder, copy, KIT_FILE, "byte", None)
        old, new = folder / "prove" / KIT_FILE, copy / "prove" / KIT_FILE
        self.assertEqual((new.stat().st_size, new.stat().st_mtime_ns), (old.stat().st_size, 10**18))
        self.assertEqual(sum(a != b for a, b in zip(old.read_bytes(), new.read_bytes())), 1)

    def test_the_summary_has_a_row_for_each_case(self):
        summary = Path(self.tmp.name) / "summary.md"
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
            self.go("accepts-false")
        rows = [row.split(" | ") for row in summary.read_text(encoding="utf-8").splitlines() if row.startswith("| ")][1:]
        self.assertEqual([row[0].split()[1] for row in rows], self.CASES)
        self.assertEqual([row[-1] == "as expected |" for row in rows], [True, False, True, False, True, True, True])

    def test_a_folder_that_is_not_a_package_is_refused(self):
        with self.assertRaises(SystemExit):
            run(Path(self.tmp.name), )

    def test_the_package_runs_with_no_checkout_on_the_path_and_an_empty_home(self):
        env = pp.clean_env(Path(self.tmp.name) / "home")
        self.assertEqual(env["PATH"], "/usr/bin:/bin")
        self.assertEqual(set(env), {"PATH", "HOME", "LANG", "TMPDIR"})

    def test_the_template_edit_stops_when_the_template_has_changed(self):
        path = Path(self.tmp.name) / "lib.rt"
        path.write_text("fn f() {}\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            pp.edit(path, pp.CONTRACT, pp.FALSE_CONTRACT)


def release(tag, published, assets, draft=False):
    return {"tag_name": tag, "published_at": published, "draft": draft, "assets": [{"name": n} for n in assets]}


class Newest(unittest.TestCase):
    def test_the_newest_published_release_with_a_linux_package_is_taken(self):
        releases = [release("v1", "2026-12-22T00:00:00Z", ["rattle-x86_64-linux.tar.gz"]),
                    release("v2", "2026-12-23T00:00:00Z", ["rattle-x86_64-linux.tar.xz"]),
                    release("v3", "2026-12-24T00:00:00Z", ["rattle-x86_64-linux.tar.xz"], draft=True),
                    release("v4", "2026-12-25T00:00:00Z", ["antt-x86_64-linux.tar.gz"])]
        self.assertEqual(pp.newest_release(releases)["tag_name"], "v2")

    def test_a_tag_picks_that_release(self):
        releases = [release("v1", "2026-12-22T00:00:00Z", ["rattle-x86_64-linux.tar.gz"]),
                    release("v2", "2026-12-23T00:00:00Z", ["rattle-x86_64-linux.tar.xz"])]
        self.assertEqual(pp.newest_release(releases, "v1")["tag_name"], "v1")

    def test_no_package_at_all_is_an_error(self):
        with self.assertRaises(SystemExit):
            pp.newest_release([release("v1", "2026-12-22T00:00:00Z", ["antt-x86_64-linux.tar.gz"])])

    def test_sums_are_read_in_both_spellings(self):
        a, b = "a" * 64, "b" * 64
        self.assertEqual(pp.sums_of(f"{a} *one.tar.xz\n{b}  two.zip\nnot a line\n"), {"one.tar.xz": a, "two.zip": b})


class Fetch(unittest.TestCase):
    def archive(self, top="rattle-x86_64-linux"):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:xz") as tar:
            data = b"version 0.1.0-preview.9\n"
            info = tarfile.TarInfo(f"{top}/VERSION")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        return buffer.getvalue()

    def fetch(self, data, digest, listed):
        assets = [{"name": "rattle-x86_64-linux.tar.xz", "browser_download_url": "https://example.test/a"}]
        if digest:
            assets[0]["digest"] = digest
        if listed:
            assets.append({"name": "SHA256SUMS", "browser_download_url": "https://example.test/s"})
        releases = [{"tag_name": "v9", "published_at": "2026-12-23T00:00:00Z", "draft": False, "assets": assets}]
        sums = f"{listed} *rattle-x86_64-linux.tar.xz\n".encode()

        def get(url, token=None):
            return json.dumps(releases).encode() if "api.github.com" in url else sums

        class Answer(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        dest = Path(self.tmp.name) / "dest"
        args = mock.Mock(repo="x/y", tag=None, dest=str(dest))
        with mock.patch.object(pp, "get", get), mock.patch.object(pp.urllib.request, "urlopen", lambda *a, **k: Answer(data)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            pp.fetch(args)
        return dest, out.getvalue()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_a_download_that_agrees_with_both_sums_is_unpacked(self):
        data = self.archive()
        good = hashlib.sha256(data).hexdigest()
        dest, out = self.fetch(data, "sha256:" + good, good)
        self.assertTrue((dest / "rattle-x86_64-linux/VERSION").is_file())
        self.assertIn("tag=v9", out)

    def test_a_download_that_differs_from_SHA256SUMS_is_refused(self):
        data = self.archive()
        good = hashlib.sha256(data).hexdigest()
        with self.assertRaises(SystemExit) as stop:
            self.fetch(data, "sha256:" + good, "0" * 64)
        self.assertIn("SHA256SUMS of the release", str(stop.exception))

    def test_a_download_that_differs_from_the_digest_of_the_asset_is_refused(self):
        data = self.archive()
        good = hashlib.sha256(data).hexdigest()
        with self.assertRaises(SystemExit) as stop:
            self.fetch(data, "sha256:" + "1" * 64, good)
        self.assertIn("digest that GitHub holds", str(stop.exception))

    def test_a_release_that_names_no_sum_is_refused(self):
        data = self.archive()
        with self.assertRaises(SystemExit) as stop:
            self.fetch(data, None, None)
        self.assertIn("names no sha256", str(stop.exception))

    def test_one_sum_is_enough_when_the_other_is_not_there(self):
        data = self.archive()
        good = hashlib.sha256(data).hexdigest()
        self.assertIn("tag=v9", self.fetch(data, None, good)[1])
        self.assertIn("tag=v9", self.fetch(data, "sha256:" + good, None)[1])

    def test_an_archive_with_another_folder_at_the_top_is_refused(self):
        data = self.archive("elsewhere")
        good = hashlib.sha256(data).hexdigest()
        with self.assertRaises(SystemExit):
            self.fetch(data, "sha256:" + good, good)


class Outside(unittest.TestCase):
    """What the fetch unpacks stays in the folder of the package."""

    def fetched(self, members):
        import io
        import tarfile
        import types
        from unittest import mock

        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w:gz") as tar:
            for name, link in members:
                m = tarfile.TarInfo(name)
                if link is None:
                    m.size = 1
                    tar.addfile(m, io.BytesIO(b"x"))
                else:
                    m.type, m.linkname = tarfile.SYMTYPE, link
                    tar.addfile(m)
        data = raw.getvalue()
        asset = {"name": pp.ARCHIVES[0], "digest": "sha256:" + hashlib.sha256(data).hexdigest(), "browser_download_url": "https://x/a"}
        releases = json.dumps([{"tag_name": "v1", "published_at": "2026", "assets": [asset]}]).encode()
        with tempfile.TemporaryDirectory() as dest, mock.patch.object(pp, "get", lambda *a: releases), \
                mock.patch.object(pp.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(data)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                pp.fetch(types.SimpleNamespace(repo="o/r", tag=None, dest=os.path.join(dest, "out")))
            except (SystemExit, tarfile.FilterError):
                return False, os.path.exists(os.path.join(dest, "out", "beside"))
            return True, os.path.exists(os.path.join(dest, "out", "beside"))

    def test_a_member_or_a_link_that_leaves_the_folder_is_refused(self):
        top = "rattle-x86_64-linux"
        self.assertEqual(self.fetched([(top + "/a", None)]), (True, False))
        for members in ([(top + "/../beside", None)], [(top + "/l", "../beside")], [(top + "/a", None), (top + "/l", "/etc")]):
            with self.subTest(members=members):
                self.assertEqual(self.fetched(members), (False, False))


if __name__ == "__main__":
    unittest.main()
