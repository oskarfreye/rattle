#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""From a red CI run to its failed tests at home: what failed and why, whose fault it looks like, and how to repeat only that.

    python3 tools/ci/red.py                  # the newest finished run of the current branch
    python3 tools/ci/red.py 52143249145      # a run, a job, a pull request (775), a commit, or the address of one of them
    python3 tools/ci/red.py 775 --run        # and repeat the failures in this checkout (x86-64 Linux; that commit's code runs here)
    python3 tools/ci/red.py --again          # after an edit: what still failed, and once that passes, what the edit reaches
    python3 tools/ci/red.py --log FILE       # the same from a log that was saved in the browser, with no network

The cause is named, not what follows from it: if a theorem fails, Bazel reports every test above it as "FAILED TO BUILD" and lists five of
them. A failed proof is repeated alone: through the crate's `theorem_test` target, or its `.dev` target where it has no such test (a trial:
only a build checks the rest and gives a verdict), without building code or the proofs of the crates below it.

Bazel runs the compiler at rattle/build/rattle. If the checkout changes nothing that a compiler is built from, that is main's, which
compiler.py fetches and checks. If it does, main's would test the old code, so it is never used: tools/incremental/build.py builds one, and
where that is missing you build it yourself and say so with --own-compiler.

A log is data. No text from it is run: a name reaches a command only if it has the exact form of a target, a test, a crate or a path, and
no command goes through a shell. Printing the commands runs nothing; `--run` runs the tested commit's code on this machine, including
tools such as `stack/controls.py` from that checkout. GitHub is only read. Exit status: 0 nothing is red, or all of it passes here; 1
something fails; 2 it could not be found out, or nothing was tested. Standard library only, and the GitHub CLI for everything but --log
and --again.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import bazel_select  # noqa: E402
import compiler  # noqa: E402

REPO = "rattle-foundation/rattle"
RED = ("failure", "timed_out", "startup_failure")
QUICK_BUILD = "tools/incremental/build.py"
QUICK_LEVEL = "O3"      # proofs run for minutes, so a compiler that takes 20 s longer to build is soon ahead of a dev build
WHY_LINES = 6
# How far to look for the same failure in runs of other changes.
OTHER_DAYS, OTHER_RUNS, OTHER_JOBS = 3, 8, 6

# What a name from a log must look like before it may stand in a command. None can begin with "-" or leave the repository.
LABEL = r"//[A-Za-z0-9_](?:[\w+-]|[./](?![./]))*:[A-Za-z0-9_](?:[\w+-]|\.(?!\.))*"
NAMES = {
    "label": re.compile(LABEL, re.A),
    "python test": re.compile(r"test_\w+(?:\.\w+)*", re.A),
    "step": re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", re.A),
    "crate": re.compile(r"[a-z][a-z0-9]*(?:[_-][a-z0-9]+)*", re.A),
    "rust test": re.compile(r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*", re.A),
    "path": re.compile(r"(?:[A-Za-z0-9_][\w+-]*(?:\.[\w+-]+)*/)*[A-Za-z0-9_][\w+-]*(?:\.[\w+-]+)*", re.A),
    "cargo target": re.compile(r"--lib|--doc|--bin [a-z][\w-]*|--test [a-z][\w-]*", re.A),
    "commit": re.compile(r"[0-9a-f]{40}"),
}


class Stop(Exception):
    """What can't be found out or done, and what to do instead: one sentence for the reader."""


def checked(kind, text):
    """The text, if it has the form of such a name from its first to its last character."""
    if not NAMES[kind].fullmatch(text):
        raise ValueError(f"not a {kind}: {text!r}")
    return text


def is_name(kind, text):
    return bool(NAMES[kind].fullmatch(text))


@dataclass
class Failure:
    """One thing to repeat. `where` is a Bazel workspace, a Cargo or stack crate, the folder of a Python test, or a changed file."""
    kind: str       # theorem, typing, build, test, python, control, ci-control, cargo, stack, step; or, with no command: gate, machine, other
    name: str
    where: str = ""
    why: list = field(default_factory=list)
    text: str = ""  # more of the log than `why` shows, to find the files that it names
    jobs: list = field(default_factory=list)

    def title(self):
        return {
            "theorem": f"proof of {self.name}", "typing": f"typing of {self.name}", "build": f"build of {self.name}", "test": f"test {self.name}", "python": f"test {self.name}",
            "control": f"planted bug in {self.name.partition(' -> ')[0]}, which {self.name.partition(' -> ')[2]} must catch",
            "ci-control": f"planted bug in {self.name}", "cargo": f"test {self.name} ({self.where})", "stack": f"tests of the stack crate {self.name}",
            "step": f"step {self.name} of tools/check.py",
        }.get(self.kind, self.name) + (f" in {self.where}" if self.kind in ("theorem", "typing", "build", "test") and self.where != "rattle" else "")


# ---- Reading a log

TIME = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?")
UNPRINTABLE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def lines_of(log):
    """A log without times, colours and control characters. Left out as well: what a step shows of its script and its environment
    (between ##[group] and ##[endgroup]), which holds the text of the pull request, and the clean-up after the last step."""
    out, hidden = [], False
    for raw in log.split("\n"):
        line = UNPRINTABLE.sub("", TIME.sub("", raw))
        if line.startswith("Post job cleanup."):
            break
        if line.startswith("##[group]"):
            hidden = True
        elif line.startswith("##[endgroup]"):
            hidden = False
        elif not hidden or line.startswith("##[error]"):
            out.append(line)
    return out


def clean(text):
    """The text without escape codes and control characters: a job name or a file name from GitHub can carry them, and
    they reach the terminal with it."""
    return UNPRINTABLE.sub("", text)


ACTION = re.compile(rf"^ERROR: \S+:\d+:\d+: (?P<what>[A-Z][\w -]*?) (?P<repo>@@?[\w.+-]*)?(?P<label>{LABEL}) failed: ", re.A)
RESULT = re.compile(rf"^(?P<label>{LABEL}) +(?P<state>FAILED TO BUILD|FAILED|TIMEOUT|FLAKY|NO STATUS)\b(?P<rest>.*)$", re.A)
SUMMARY = re.compile(rf"^(?P<state>FAILED|TIMEOUT): (?P<label>{LABEL}) \(Summary\)$", re.A)
OUTPUT = "==================== Test output for "
WORKSPACE = re.compile(r"^(?:tests|proofs) shard \d+/\d+: \d+ target\(s\) of (?P<ws>\S+), about ", re.A)
REASON = re.compile(r"^\s*(?:error(?:\[\w+\])?:|(?:FAILED|FAIL|ERROR)\b|AssertionError|thread '.*panicked at|assertion .*failed|\S+: (?:error|FAILED|No such file)|"
                    r"cmp: |\S+ \S+ differ:|exited with [1-9])")


TOO_LONG = "the messages were too long for the log"
DROPPED = re.compile(r"^std(?:err|out) \(\S+\) (?P<bytes>\d+) exceeds maximum size")


def reasons(lines, most=WHY_LINES):
    """The lines that say why: errors, each with the place below it; without any, the last lines."""
    out = []
    for n, line in enumerate(lines):
        if DROPPED.match(line):
            out.append(f"{TOO_LONG} ({int(DROPPED.match(line)['bytes']) // 1000} KB): the command below shows them")
        if REASON.match(line) and line not in out:
            out.append(line)
            out += [below for below in lines[n + 1:n + 4] if below.lstrip().startswith("--> ")][:1]
            if " panicked at " in line:
                out += lines[n + 1:n + 2]
    return (out or [line for line in lines if line.strip()][-3:])[:most]


def read_bazel(lines):
    """(failures, flaky tests, tests that could not be built)."""
    ws = next((m["ws"] for m in map(WORKSPACE.match, lines) if m), "rattle")
    ws = ws if is_name("path", ws) else "rattle"
    found, flaky, unbuilt = {}, {}, []
    for n, line in enumerate(lines):
        m = ACTION.match(line)
        if m:
            end = next((k for k in range(n + 1, len(lines)) if lines[k].startswith(("ERROR: ", "INFO: ", "==="))), len(lines))
            # A typing failure is a kind of its own: the `.dev` target of a crate runs the theorem step only, and the build of a
            # crate with `proves_on_build = False` runs neither step.
            step = re.fullmatch(r"Checking the (theorem|contracts|typing) of", m["what"])
            kind = "build" if not step else "typing" if step[1] == "typing" else "theorem"
            where = "rattle" if m["repo"] else ws
            found.setdefault((kind, where, m["label"]), Failure(kind, m["label"], where, reasons(lines[n + 1:end]), "\n".join(lines[n + 1:end])))
            continue
        m = RESULT.match(line) or SUMMARY.match(line)
        if not m:
            continue
        label, state = m["label"], m["state"]
        if state == "FLAKY":
            flaky[label] = m["rest"].strip(" ,")
        elif state in ("FAILED TO BUILD", "NO STATUS"):
            unbuilt.append(label)
        elif ("test", ws, label) not in found:
            starts = [k for k, text in enumerate(lines) if text == f"{OUTPUT}{label}:"]
            block = []
            if starts:
                end = next((k for k in range(starts[-1] + 1, len(lines)) if lines[k].startswith("=" * 40)), len(lines))
                block = lines[starts[-1] + 1:end]
            why = reasons(block)
            found["test", ws, label] = Failure("test", label, ws, ["it ran out of its time"] + why if state == "TIMEOUT" else why, "\n".join(block))
    if unbuilt and not any(f.kind in ("theorem", "typing", "build") for f in found.values()):
        for label in unbuilt:
            found["test", ws, label] = Failure("test", label, ws, ["Bazel could not build it"])
        unbuilt = []
    return list(found.values()), flaky, unbuilt


STEP = re.compile(r"^FAILED   (?P<id>\S+) \(\d+ s\)$")
UNITTEST = re.compile(r"^(?:FAIL|ERROR): (?P<name>\w+) \((?P<path>[\w.]+)\)", re.A)
COUNTS = re.compile(r"^FAILED \((?P<counts>[^)]*)\)$")
MISSED = re.compile(r"^MISSED  \S+ \((?P<path>[^)\s]+)\): ")
STACK_CRATE = re.compile(r"^== (?P<crate>\S+)$")


def read_check(lines):
    """The failures of tools/check.py: single tests where the log names all of them, else the step."""
    out = []
    for n, line in enumerate(lines):
        m = STEP.match(line)
        if not m or not is_name("step", m["id"]):
            continue
        step, block = m["id"], []
        for below in lines[n + 1:]:
            if below.startswith("    run it alone: ") or below and not below.startswith("    "):
                break
            block.append(below[4:])
        text = "\n".join(block)
        tests, missed, crates, crate, failed = {}, [], {}, None, 0
        for k, below in enumerate(block):
            t, c = UNITTEST.match(below), COUNTS.match(below)
            if t:
                # Since Python 3.11 the path ends with the test's name.
                name = t["path"] if t["path"].endswith("." + t["name"]) else f"{t['path']}.{t['name']}"
                end = next((e for e in range(k + 2, len(block)) if block[e].startswith(("=" * 70, "-" * 70))), len(block))
                tests.setdefault(name, block[k + 1:end])
            elif c:
                failed += sum(int(x) for x in re.findall(r"(?:failures|errors)=(\d+)", c["counts"]))
            elif MISSED.match(below):
                missed.append((MISSED.match(below)["path"], below))
            elif STACK_CRATE.match(below):
                crate = STACK_CRATE.match(below)["crate"]
            elif below.startswith("test result: FAILED") and crate:
                crates[crate] = [x for x in block[:k] if " panicked at " in x or x.startswith("assertion ")][-WHY_LINES:]
        if tests and len(tests) >= failed and all(is_name("python test", name) for name in tests):
            out += [Failure("python", name, step, _last_error(why), "\n".join(why)) for name, why in tests.items()]
        elif missed and all(is_name("path", path) for path, _ in missed):
            out += [Failure("ci-control", path, step, [why], why) for path, why in dict(missed).items()]
        elif step == "stack-tests" and crates and all(is_name("crate", name) for name in crates):
            out += [Failure("stack", name, step, why, text) for name, why in crates.items()]
        else:
            out.append(Failure("step", step, step, reasons(block), text))
    return out


def _last_error(block):
    """Of a traceback, the exception and the deepest line of a test or script."""
    places = [x.strip() for x in block if x.startswith('  File "')]
    error = [x for x in block if x and not x.startswith((" ", "Traceback", "-", "="))]
    return (places[-1:] + error)[:WHY_LINES]


CONTROL = re.compile(r"^FAIL (?P<path>\S+): (?P<rest>.*)$")
CAUGHT_BY = re.compile(r"(?:^|.*) -> (?P<tests>[\w:]+(?:, [\w:]+)*)$", re.A)


def read_controls(lines):
    """The planted bugs of stack/controls.py that were not caught as they should be. The planted text can have many lines."""
    out = []
    for n, line in enumerate(lines):
        m = CONTROL.match(line)
        if not m or not is_name("path", m["path"]):
            continue
        for k in range(n, min(n + 40, len(lines))):
            end = CAUGHT_BY.match(lines[k])
            if end:
                why = [x.strip() for x in lines[k + 1:k + 2] if x.startswith("     ")]
                out.append(Failure("control", f"{m['path']} -> {end['tests']}", m["path"].split("/")[0], why, f"stack/{m['path']}"))
                break
    return out


RUNNING = re.compile(r"^\s+(?:Running (?:unittests )?\S+ \(|Doc-tests )")
RUST_FAILED = re.compile(r"^test (?P<name>.+?) \.\.\. FAILED$")
RERUN = re.compile(r"^error: (?:test|doctest) failed, to rerun pass `-p (?P<crate>\S+) (?P<target>--[a-z]+(?: \S+)?)`$")


def read_cargo(lines):
    """The failed tests of `cargo test`: Cargo says after each program how to name it."""
    out, names, start = [], [], 0
    for n, line in enumerate(lines):
        if RUNNING.match(line):
            names, start = [], n
        elif RUST_FAILED.match(line):
            names.append(RUST_FAILED.match(line)["name"])
        m = RERUN.match(line)
        if m and is_name("crate", m["crate"]) and is_name("cargo target", m["target"]):
            exact = names if m["target"] != "--doc" and all(is_name("rust test", x) for x in names) else []
            out += [Failure("cargo", name, f"{m['crate']} {m['target']}", reasons(lines[start:n]), "\n".join(lines[start:n])) for name in exact or [""]]
    return out


BROKE = re.compile(r"received a shutdown signal|lost communication with the server|No space left on device|runner encountered an error|"
                   r"Server terminated abruptly|^##\[error\].*(?:HTTP(?: Error)? 5\d\d|[Cc]onnection (?:reset|refused|timed out)|Could not resolve host|ETIMEDOUT|ECONNRESET)")
LIMIT = re.compile(r"exceeded the maximum execution time")
ENDED = re.compile(r"^##\[error\]Process completed with exit code \d+\.$")


def read_other(lines, job):
    """What a job says about itself when no reader knows it: its error lines, or what stands above the end."""
    errors = [x.removeprefix("##[error]") for x in lines if x.startswith("##[error]") and not ENDED.match(x)]
    end = next((n for n, x in enumerate(lines) if ENDED.match(x)), len(lines))
    above = [x for x in lines[max(0, end - 200):end] if x.strip()]
    return Failure("other", job, why=(errors or above[-4:])[:WHY_LINES], text="\n".join(errors + above[-60:]))


def read_gate(lines):
    """Why ci-ok is red although no other job is."""
    start = next((n for n, x in enumerate(lines) if x == "## ci-ok"), None)
    why = [x.removeprefix("##[error]") for x in lines if x.startswith("##[error]") and not ENDED.match(x)]
    if start is not None:
        why += [x[2:] for x in lines[start:] if x.startswith("- ")]
    return Failure("gate", "ci-ok", why=why[:WHY_LINES])


@dataclass
class Reading:
    failures: list
    flaky: dict
    unbuilt: list
    merge: tuple = ()    # (the commit of the change, the commit of main that CI merged it into)


MERGE = re.compile(r"^HEAD is now at [0-9a-f]+ Merge ([0-9a-f]{40}) into ([0-9a-f]{40})$")


def checkout_merge(log):
    """(the commit of the change, the commit of main that CI merged it into), from the checkout step: git's
    `HEAD is now at` line sits inside the step's `##[group]Checking out the ref`, which lines_of leaves out
    as hidden, so it is read here. Only that group holds it: the step's own `Run actions/checkout@...` group
    does not, and neither does any other step."""
    group = ""
    for raw in log.split("\n"):
        line = UNPRINTABLE.sub("", TIME.sub("", raw))
        if line.startswith("##[group]"):
            group = line[len("##[group]"):].strip()
        elif line.startswith("##[endgroup]"):
            group = ""
        elif group == "Checking out the ref":
            m = MERGE.match(line)
            if m:
                return m.groups()
    return ()


def read(log, job="this log"):
    """Everything that one job's log says about its failures."""
    lines = lines_of(log)
    failures, flaky, unbuilt = read_bazel(lines)
    failures += read_check(lines) + read_controls(lines) + read_cargo(lines)
    if job == "ci-ok":
        failures = [read_gate(lines)]
    if not failures:
        broke = [x for x in lines if BROKE.search(x) or LIMIT.search(x)]
        failures = [Failure("machine", job, why=broke[:3])] if broke else [read_other(lines, job)]
    for failure in failures:
        failure.jobs.append(job)
    return Reading(failures, flaky, unbuilt, checkout_merge(log))


def joined(readings):
    """One list for all jobs: the same failure in 28 jobs is one."""
    out, flaky, unbuilt = {}, {}, set()
    for reading in readings:
        flaky.update(reading.flaky)
        unbuilt.update(reading.unbuilt)
        for f in reading.failures:
            kept = out.setdefault((f.kind, f.name, f.where), f)
            if kept is not f:
                kept.jobs += [job for job in f.jobs if job not in kept.jobs]
    red = {f.name for f in out.values()}
    merge = next((r.merge for r in readings if r.merge), ())
    return Reading(list(out.values()), {k: v for k, v in flaky.items() if k not in red}, sorted(unbuilt), merge)


# ---- GitHub, only read

class GitHub:
    def __init__(self, repo, run=subprocess.run):
        self.repo, self.run = repo, run

    def _ask(self, path, *options):
        try:
            done = self.run(["gh", "api", "--hostname", "github.com", *options, f"repos/{self.repo}/{path}"], capture_output=True, timeout=120)
        except FileNotFoundError:
            raise Stop("The GitHub CLI `gh` is not installed: get it from https://cli.github.com, or save the job's log in the browser "
                       "and pass it with --log FILE.") from None
        except subprocess.TimeoutExpired:
            raise Stop("GitHub does not answer: try again, or save the job's log in the browser and pass it with --log FILE.") from None
        return done.returncode, done.stdout, done.stderr.decode("utf-8", "replace")

    def _failed(self, code, said, what):
        if code == 4 or "gh auth login" in said or "HTTP 401" in said:
            return Stop("The GitHub CLI is not logged in: run `gh auth login`, or save the job's log in the browser and pass it with --log FILE.")
        if "HTTP 404" in said:
            return Stop(f"GitHub knows no {clean(what)}: check the number, or name the repository with --repo.")
        if "HTTP 403" in said or "HTTP 429" in said:
            return Stop("GitHub refuses more questions for now (its limit per hour) or this login may not read that: `gh api rate_limit` tells which.")
        if "HTTP " in said:
            return Stop(f"GitHub answered with an error ({clean(said.strip())[:120]}): try again.")
        return Stop("GitHub can't be reached: with no network, `--again` repeats the last failures and `--log FILE` reads a saved log.")

    def get(self, path, what="such page"):
        code, out, said = self._ask(path)
        if code:
            raise self._failed(code, said, what)
        try:
            return json.loads(out)
        except ValueError:
            raise Stop("GitHub's answer can't be read: try again.") from None

    def pages(self, path, key=None, most=30):
        """All entries of a list, which comes in pages of 100."""
        out = []
        for page in range(1, most + 1):
            got = self.get(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            got = got[key] if key else got
            out += got
            if len(got) < 100:
                break
        return out

    def log(self, job_id):
        """A job's log, or None if GitHub has none (it is deleted after 90 days, and a job that never began has none)."""
        path = f"actions/jobs/{int(job_id)}/logs"
        code, out, said = self._ask(path, "--allow-escape-sequences")
        if code and "unknown flag" in said:
            code, out, said = self._ask(path)
        if code and ("HTTP 404" in said or "HTTP 410" in said):
            return None
        if code:
            raise self._failed(code, said, "job with this number")
        return out.decode("utf-8", "replace")

    def notes(self, job_id):
        """What GitHub itself wrote about a job: it says there that a machine was lost."""
        try:
            return [n.get("message") or "" for n in self.get(f"check-runs/{int(job_id)}/annotations") if n.get("annotation_level") == "failure"]
        except Stop:
            return []


ADDRESS = re.compile(r"^https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/(?:actions/runs/(?P<run>\d+)(?:/attempts/\d+)?(?:/job/(?P<job>\d+))?|"
                     r"pull/(?P<pull>\d+)|commit/(?P<commit>[0-9a-f]{7,40}))(?:[/?#].*)?$")


def newest(runs):
    """The newest run of each workflow, in the order of the list."""
    out = {}
    for run in runs:
        out.setdefault(run["workflow_id"], run)
    return list(out.values())


def runs_of(gh, word, branch):
    """(the runs to look at, the one job that was asked for, what was asked for). Several workflows can judge one commit."""
    if word is None:
        if not branch:
            raise Stop("This checkout is on no branch: name a run, a pull request or a commit.")
        found = [r for r in gh.get(f"actions/runs?branch={quoted(branch)}&status=completed&per_page=50")["workflow_runs"]]
        if not found:
            raise Stop(f"No finished run of the branch {branch}: push it, or name a run, a pull request or a commit.")
        return newest(r for r in found if r["head_sha"] == found[0]["head_sha"]), None, f"the branch {branch}"
    m = ADDRESS.match(word)
    if m:
        gh.repo = m["repo"]
        kind, value = next((k, m[k]) for k in ("job", "run", "pull", "commit") if m[k])
    elif re.fullmatch(r"#?\d{1,7}", word):
        kind, value = "pull", word.lstrip("#")
    elif re.fullmatch(r"\d+", word):
        kind, value = "number", word
    elif re.fullmatch(r"[0-9a-f]{7,40}", word):
        kind, value = "commit", word
    else:
        raise Stop(f"{word!r} is no run, job, pull request or commit, nor the address of one.")
    if kind in ("run", "number"):
        try:
            return [gh.get(f"actions/runs/{value}", "run or job with this number")], None, f"run {value}"
        except Stop as why:
            if kind == "run" or "knows no" not in str(why):
                raise
        kind = "job"
    if kind == "job":
        job = gh.get(f"actions/jobs/{value}", "run or job with this number")
        return [gh.get(f"actions/runs/{int(job['run_id'])}")], job, f"job {value}"
    sha = gh.get(f"pulls/{value}", "such pull request")["head"]["sha"] if kind == "pull" else gh.get(f"commits/{value}", "such commit")["sha"]
    found = gh.get(f"actions/runs?head_sha={checked('commit', sha)}&per_page=100")["workflow_runs"]
    what = f"pull request #{value}" if kind == "pull" else f"commit {sha[:9]}"
    if not found:
        raise Stop(f"No run of {what} ({sha[:9]}) yet: CI has not started, or waits for a maintainer's approval.")
    return newest(found), None, what


def quoted(text):
    from urllib.parse import quote
    return quote(text, safe="")


def change_of(gh, run):
    """(number of the pull request or None, the files of the change, the branch it goes to). GitHub names no pull request in the run of
    a fork, and none for a commit that a later push replaced: that one is found by its branch, and its files by comparing commits."""
    sha, branch = checked("commit", run["head_sha"]), run.get("head_branch") or ""
    owner = ((run.get("head_repository") or {}).get("owner") or {}).get("login")
    if branch == "main" and run.get("event") != "pull_request":
        return None, [clean(f["filename"]) for f in gh.get(f"commits/{sha}").get("files", [])], "main"
    pulls = [p for p in run.get("pull_requests") or [] if p["head"]["sha"] == sha] or [p for p in gh.get(f"commits/{sha}/pulls") if p["head"]["sha"] == sha]
    if pulls:
        number = int(pulls[0]["number"])
        return number, [clean(f["filename"]) for f in gh.pages(f"pulls/{number}/files")], pulls[0]["base"]["ref"]
    pulls = gh.get(f"pulls?state=all&head={quoted(owner + ':' + branch)}") if owner and branch else []
    base = pulls[0]["base"]["ref"] if pulls else "main"
    files = [clean(f["filename"]) for f in gh.get(f"compare/{quoted(base)}...{sha}").get("files", [])]
    return int(pulls[0]["number"]) if pulls else None, files, base


def readings_of(gh, jobs, pool):
    """What the logs of these jobs say, or, without a log, what GitHub says about the job."""
    def one(job):
        name = clean(job["name"])
        log = gh.log(job["id"])
        if log is not None:
            return read(log, name)
        notes = gh.notes(job["id"])
        step = next((s["name"] for s in job.get("steps") or [] if s.get("conclusion") in RED), None)
        why = [clean(x) for note in notes for x in note.splitlines()[:1]]
        broke = any(BROKE.search(x) or LIMIT.search(x) for x in why)
        said = why + [f"its log is gone (GitHub keeps one for 90 days){'; failed step: ' + clean(step) if step else ''}: "
                      "run the job again on GitHub, or push again"]
        return Reading([Failure("machine" if broke else "other", name, why=said, jobs=[name])], {}, [])
    return list(pool.map(one, jobs))


# ---- Whose fault

PATH = re.compile(r"[\w.+-]+(?:/[\w.+-]+)+\.\w+", re.A)


def group_verdicts(verdicts):
    """(who, why, how many) of the distinct verdicts, each after its first: the same reason for several failures is said once."""
    seen = {}
    for who, why in verdicts:
        row = seen.setdefault((who, why), [who, why, 0])
        row[2] += 1
    return list(seen.values())


def touched_by(failure, changed):
    """The changed files that a failure is about: its log names them, or they are in its folder. Each line is cut short before
    the search: on a very long line the path search takes quadratic time."""
    named = set()
    for line in "\n".join([*failure.why, failure.text]).splitlines():
        named.update(m.group(0) for m in PATH.finditer(line[:1000]))
    ends = {"/".join(x.split("/")[-3:]) for x in named if x.count("/") >= 2}
    folder = ""
    if failure.kind in ("theorem", "typing", "build", "test"):
        folder = f"{failure.where}/{failure.name[2:].partition(':')[0]}/"
    elif failure.kind == "stack":
        folder = f"stack/{failure.name}/"
    elif failure.kind == "control":
        folder = f"stack/{failure.where}/"
    elif failure.kind == "ci-control":
        named.add(failure.name)
    elif failure.kind == "python":
        ends.add(failure.name.split(".")[0] + ".py")
    return [p for p in changed if p in named or (folder and p.startswith(folder)) or any(p.endswith("/" + x) for x in named if x.count("/") >= 1)
            or "/".join(p.split("/")[-3:]) in ends or p.split("/")[-1] in ends]


def sign_of(failure):
    """What the same failure looks like in another run: the name and every reason without what differs from machine to
    machine. None when no reason is left to compare: a "too long for the log" failure says nothing about its cause, and
    two failures are never the same on that alone."""
    why = tuple(x for x in (re.sub(r"/\S+/", "/", re.sub(r"\d+", "0", x)).strip() for x in failure.why) if x and TOO_LONG not in x)
    return (failure.kind, failure.name, why) if why else None


def is_base_run(gh, run, base):
    """Whether this run is a run of the base branch itself. A run whose head branch is named like the base is
    not one of the base's when it is a pull request of a fork: a fork's own `main` has that name too, and its
    red run is not a red run of the base. Only a run that is no pull request, or whose head repository is
    this one, counts."""
    if run.get("head_branch") != base:
        return False
    if run.get("event") != "pull_request":
        return True
    return ((run.get("head_repository") or {}).get("full_name")) == gh.repo


def branch_of(gh, other, base):
    """The branch a run's head is named as, for the report and for judge. A fork's own `main` is not the
    base's `main`, so it is named by the fork, and judge does not call a red run there a red run of the base."""
    branch = clean(other.get("head_branch") or "")
    if is_base_run(gh, other, base):
        return branch
    if branch == base:
        owner = ((other.get("head_repository") or {}).get("owner") or {}).get("login") or "fork"
        return f"{owner}/{branch}"
    return branch


def elsewhere(gh, run, failures, pool, base="main"):
    """{sign: [(run, branch)]} of failures that runs of other changes had in the same days. Red runs of the base branch
    are asked first: only a red run there lets a failure be called the base's, never another change stacked on this one."""
    wanted = {re.sub(r"\d+", "", job) for f in failures for job in f.jobs}
    made = datetime.strptime(run["created_at"], "%Y-%m-%dT%H:%M:%SZ")
    span = "..".join((made + timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%SZ") for d in (-OTHER_DAYS, OTHER_DAYS))
    path = f"actions/workflows/{int(run['workflow_id'])}/runs?status=failure"
    runs = gh.get(f"{path}&per_page=100&created={span}")["workflow_runs"]
    main_runs = gh.get(f"{path}&per_page=20&created={span}&branch={quoted(base)}")["workflow_runs"]
    runs = [r for r in runs + main_runs if r["head_sha"] != run["head_sha"] and r["head_branch"] != run["head_branch"]]
    runs = list({r["id"]: r for r in runs}.values())
    runs.sort(key=lambda r: abs(datetime.strptime(r["created_at"], "%Y-%m-%dT%H:%M:%SZ") - made))

    def red_jobs(other):
        jobs = gh.get(f"actions/runs/{int(other['id'])}/jobs?per_page=100")["jobs"]
        return [(other, j) for j in jobs if j["conclusion"] in RED and re.sub(r"\d+", "", j["name"]) in wanted][:OTHER_JOBS]

    # Most red runs are red for another reason, and each costs one question: only those with such a job count. The base
    # branch is looked at even when many other branches are nearer in time.
    base_runs = [r for r in runs if is_base_run(gh, r, base)]
    other_runs = [r for r in runs if not is_base_run(gh, r, base)]
    alike = [jobs for jobs in pool.map(red_jobs, base_runs[:4]) if jobs]
    other_alike = [jobs for jobs in pool.map(red_jobs, other_runs[:3 * OTHER_RUNS]) if jobs]
    found = [pair for jobs in alike + other_alike[:OTHER_RUNS] for pair in jobs]
    out = {}
    for (other, job), log in zip(found, pool.map(lambda x: gh.log(x[1]["id"]), found)):
        for f in read(log, clean(job["name"])).failures if log else []:
            sign = sign_of(f)
            if sign is None:
                continue
            seen = out.setdefault(sign, [])
            if branch_of(gh, other, base) not in [b for _, b in seen]:
                seen.append((other["id"], branch_of(gh, other, base)))
    return out


def judge(failure, changed, others, base="main"):
    """(whose fault it looks like, why). `others` is None if it was not looked up; `base` is the branch the change goes into."""
    if failure.kind == "gate":
        # What ci-ok itself says: a cancelled or skipped job makes it red, and that is not "every test passed".
        said = "; ".join(clean(x) for x in failure.why)
        return "CI's rules", said or "ci-ok is red without saying why: look at its page"
    if failure.kind == "machine":
        return "the machine", ("it ran out of time: a hang or a slow machine, and a hang can be the change's fault"
                               if any(map(LIMIT.search, failure.why)) else "it broke off: run the job again on GitHub")
    if any("No test targets were found" in x for x in failure.why + [failure.text]):
        return "CI's rules", "Bazel was asked to test targets that have no test"
    mine = touched_by(failure, changed)
    inputs = [p for p in changed if compiler.is_input(p)] if failure.kind in ("theorem", "typing", "build", "test") else []
    sign = sign_of(failure)
    same = (others or {}).get(sign, []) if sign is not None else []
    runs = ", ".join(f"{i} ({clean(b)})" for i, b in same[:3])
    base_name = clean(base)
    if same and mine:
        return "open", f"the change touches {clean(mine[0])}, yet other changes fail the same way: runs {runs}"
    if same:
        if any(b == base_name for _, b in same):
            return "the base", f"{base_name} fails the same way, and this change touches no file that it names: runs {runs}"
        if inputs:
            return "open", f"the change touches {clean(inputs[0])}, which the compiler or the library is built from; other changes fail the " \
                           f"same way but no red run of {clean(base)} does: runs {runs}"
        return "open", f"other changes fail the same way, but no red run of {clean(base)} does: one of them may have broken it: runs {runs}"
    if mine:
        return "the change", f"it touches {clean(mine[0])}" + (f" and {len(mine) - 1} more that this is about" if len(mine) > 1 else "")
    if not changed:
        return "open", "the files of the change are not known"
    unseen = "" if others is None else " and no other red run of these days has the same failure"
    if inputs:
        return "the change", f"probably: it touches {clean(inputs[0])}, which the compiler or the library is built from{unseen}"
    beside = [p for p in changed if p.startswith("stack/")] if failure.kind in ("control", "stack") else []
    if beside:
        return "the change", f"probably: it touches {clean(beside[0])}, which this crate may use{unseen}"
    return "open", f"the change touches none of the files that it names{unseen}"


# ---- The commands

@dataclass
class Command:
    cwd: str            # from the root of the repository
    argv: list
    failures: list      # the names of what it repeats
    needs_compiler: bool = False
    trial: bool = False  # a `.dev` target: runs the theorem step only, a trial

    def text(self):
        line = shlex.join(self.argv)
        return line if self.cwd == "." else f"(cd {shlex.quote(self.cwd)} && {line})"


PYTHON = "python3"


def planted(path, tests, root, load=True):
    """The words that make stack/controls.py run this one planted bug, by its place in the list as it is now; or its crate if it is not
    found. Without `load` the checkout's stack/controls.py is not imported: printing commands runs nothing from that commit."""
    crate = path.split("/")[0]
    if not load:
        return [[crate]]
    try:
        spec = importlib.util.spec_from_file_location("stack_controls", root / "stack" / "controls.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        ignored = module.IGNORED.get("linux", set())
        rows = [c for c in module.CONTROLS if not ignored.intersection(module.tests_of(c))]
        hits = [c for c in rows if c[1] == path and ", ".join(module.tests_of(c)) == tests]
        if hits:
            of_crate = [c for c in rows if c[0] == hits[0][0]]
            return [[c[0], "--shard", f"{of_crate.index(c) + 1}/{len(of_crate)}"] for c in hits if c[0] == hits[0][0]]
    except (OSError, SyntaxError, AttributeError, ImportError):
        pass
    return [[crate]]


def starlark_calls(text, macros):
    """(macro, body) for each call of one of these macros in a BUILD file, its parentheses balanced; strings and comments are skipped."""
    for m in re.finditer(rf"\b(?:{'|'.join(macros)})\s*\(", text):
        start, depth, quote, comment = m.end(), 1, "", False
        for at in range(start, len(text)):
            ch = text[at]
            if comment:
                comment = ch != "\n"
            elif quote:
                if ch == "\\":
                    continue
                if ch == quote and text[at - 1] != "\\":
                    quote = ""
            elif ch == "#":
                comment = True
            elif ch in "\"'":
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if not depth:
                    yield m.group(0).split("(")[0].strip(), text[start:at]
                    break


def value_of(body, key):
    m = re.search(rf'\b{key}\s*=\s*"([^"]+)"', body)
    return m[1] if m else ""


def proof_target(root, ws, label, kind="theorem"):
    """(the verb and the target that repeat a failed theorem or typing step), or None if no target here is known to.

    A `theorem_test` builds only its crate's proof, and the verdict of a program needs the typing of its `.crate`. A `.crate` target
    without a `theorem_test` has a `.dev` script that rechecks the theorem, and no more. Any other target's build checks its proof,
    unless the crate says `proves_on_build = False`: that build is green and has left the failed step out."""
    package, _, name = label[2:].partition(":")
    try:
        text = (root / ws / package / "BUILD.bazel").read_text(encoding="utf-8")
    except OSError:
        return "build", label
    stem = name.removesuffix(".crate")
    crates = ["rattle_library", "rattle_binary", "printed_crate"]
    calls = list(starlark_calls(text, ["theorem_test", "verdict_test", *crates]))
    for macro, body in calls:
        proves = macro == "theorem_test" and value_of(body, "crate").rpartition(":")[2] == name
        if kind == "typing" and stem != name:
            proves = proves or macro == "verdict_test" and value_of(body, "program").rpartition(":")[2] == stem
        target = f"//{package}:{value_of(body, 'name')}"
        if proves and is_name("label", target):
            return "build", target
    own = [(macro, body) for macro, body in calls if macro in crates and value_of(body, "name") == stem]
    if kind == "theorem" and stem != name and own:
        target = f"//{package}:{stem}.dev"
        if is_name("label", target):
            return "run", target
    # `printed_crate` (compiler/backend/abi/tables/listings/defs.bzl) always says it.
    if any(macro == "printed_crate" or re.search(r"\bproves_on_build\s*=\s*False\b", body) for macro, body in own):
        return None
    return "build", label


def unrepeated(failures, root):
    """The failed proof steps that no command here repeats."""
    return [f for f in failures if f.kind in ("theorem", "typing")
            and proof_target(root, checked("path", f.where), checked("label", f.name), f.kind) is None]


def show_unrepeated(failures):
    for f in failures:
        print(f"\nNot repeated here: the {clean(f.title())}. A build of that target leaves the step out (`proves_on_build = False`), and its "
              "BUILD file has no test that needs it. Only the CI job, or a target that depends on this proof, shows whether it passes.")


def commands(failures, root, load_controls=True):
    """The commands that repeat these failures and nothing else, the quick ones first. Every name is checked here once more."""
    out, bazel, runs = [], {}, []
    for f in failures:
        if f.kind == "python":
            name = checked("python test", f.name)
            files = [p for p in tracked(root, f"*/{name.split('.')[0]}.py") if is_name("path", p)]
            if len(files) == 1:
                out.append(Command(str(Path(files[0]).parent.as_posix()), [PYTHON, "-B", "-m", "unittest", name], [f.name]))
            else:
                out.append(Command(".", [PYTHON, "tools/check.py", "--only", checked("step", f.where)], [f.name]))
        elif f.kind == "step":
            out.append(Command(".", [PYTHON, "tools/check.py", "--only", checked("step", f.name)], [f.name]))
        elif f.kind == "ci-control":
            out.append(Command(".", [PYTHON, "tools/ci/controls.py", checked("path", f.name)], [f.name]))
        elif f.kind == "control":
            path, _, tests = f.name.partition(" -> ")
            for words in planted(checked("path", path), tests, root, load_controls):
                out.append(Command(".", [PYTHON, "stack/controls.py", checked("crate", words[0]), *words[1:]], [f.name]))
        elif f.kind == "stack":
            out.append(Command(".", ["stack/test.sh", checked("crate", f.name)], [f.name]))
        elif f.kind == "cargo":
            crate, _, target = f.where.partition(" ")
            exact = ["--", "--exact", checked("rust test", f.name)] if f.name else []
            out.append(Command("antt", ["cargo", "test", "--locked", "-p", checked("crate", crate), *checked("cargo target", target).split(), *exact], [f.name]))
        elif f.kind in ("theorem", "typing", "build", "test"):
            ws = checked("path", f.where)
            label = checked("label", f.name)
            verb, target, rank = "test", label, 2
            if f.kind == "build":
                verb, rank = "build", 1
            elif f.kind in ("theorem", "typing"):
                repeats = proof_target(root, ws, label, f.kind)
                if repeats is None:
                    continue  # `unrepeated` names it.
                verb, target = repeats
                rank = 0 if f.kind == "theorem" else 1
            if verb == "run":
                runs.append((rank, ws, checked("label", target), f))
            else:
                group = bazel.setdefault((ws, verb), {"labels": [], "failures": [], "rank": rank, "long": False})
                group["labels"].append(target)
                group["failures"].append(f.name)
                group["rank"] = min(group["rank"], rank)
                group["long"] = group["long"] or TOO_LONG in "".join(f.why)
    for rank, ws, target, f in sorted(runs, key=lambda x: (x[0], x[1], x[2])):
        here = root / ws
        flags = [*bazel_select.BUILD_FLAGS, *([bazel_select.local_lock(here)] if here.is_dir() else [])]
        if TOO_LONG in "".join(f.why):
            flags.append("--experimental_ui_max_stdouterr_bytes=-1")
        out.append(Command(ws, ["bazel", "run", *flags, target], [f.name], True, target.endswith(".dev")))
    for (ws, verb), group in sorted(bazel.items(), key=lambda x: (x[1]["rank"], x[0][1], x[0][0])):
        here = root / ws
        flags = [*bazel_select.BUILD_FLAGS, *([bazel_select.local_lock(here)] if here.is_dir() else [])]
        if group["long"]:
            flags.append("--experimental_ui_max_stdouterr_bytes=-1")
        if verb == "build":
            # The proofs of the tests beside a program are validations: not what failed.
            argv = ["bazel", "build", *flags, "--norun_validations"]
        else:
            argv = ["bazel", "test", *flags, "--test_output=errors"]
        out.append(Command(ws, [*argv, *sorted(set(group["labels"]))], sorted(set(group["failures"])), True))
    merged = {}
    for command in out:
        key = (command.cwd, tuple(command.argv))
        if key in merged:
            kept = merged[key]
            kept.failures += [name for name in command.failures if name not in kept.failures]
            kept.needs_compiler = kept.needs_compiler or command.needs_compiler
            kept.trial = kept.trial or command.trial
        else:
            merged[key] = command
    return list(merged.values())


# ---- This checkout

def git(root, *args):
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, encoding="utf-8", errors="replace")
    return done.stdout if done.returncode == 0 else None


def tracked(root, pattern):
    return [p for p in (git(root, "ls-files", "-z", "--", pattern) or "").split("\0") if p]


def edited_since(root, rev):
    """The files that differ between a commit and what is in the folder now, with the new ones."""
    known = git(root, "diff", "--name-only", "-z", "--no-renames", rev, "--")
    if known is None:
        return None
    return sorted({p for p in (known + (git(root, "ls-files", "--others", "--exclude-standard", "-z") or "")).split("\0") if p})


def base_of(root, merged_into=None):
    """The commit of main that this checkout stands on."""
    for rev in (merged_into, "refs/check/main", "upstream/main", "origin/main", "main"):
        found = rev and git(root, "merge-base", "HEAD", rev)
        if found:
            return found.strip()
    return None


def inputs_now(root):
    """A hash of everything in the folder that a compiler is built from, edits included."""
    h = hashlib.sha256(compiler.stamp("HEAD", root).encode())
    for path in edited_since(root, "HEAD") or []:
        if compiler.is_input(path):
            file = root / path
            h.update(f"\n{path} {compiler.sha256_of(file) if file.is_file() else 'gone'}".encode())
    return h.hexdigest()


def compiler_note(root, changed):
    """(the files among these that a compiler is built from, a sentence on which compiler the tests need)."""
    if changed is None:
        return None, "It is not known what this checkout changes (no main to compare with), so check that rattle/build/rattle is built from it."
    inputs = [p for p in changed if compiler.is_input(p)]
    if not inputs:
        return [], "Nothing here changes the compiler, so main's finished one is right."
    much = f"{inputs[0]}{f' and {len(inputs) - 1} more' if len(inputs) > 1 else ''}"
    if (root / QUICK_BUILD).is_file():
        return inputs, f"The change touches what the compiler is built from ({much}), so {QUICK_BUILD} builds one with it."
    return inputs, (f"The change touches what the compiler is built from ({much}): main's compiler lacks it and would test the old code, and there is no "
                    "quick build here: build it with bootstrap.sh (about 45 min), then add --own-compiler.")


def compiler_commands(root, base, inputs):
    """How a person gets that compiler to where Bazel looks for it."""
    if inputs is None:
        return []
    if not inputs:
        return [f"{PYTHON} tools/ci/compiler.py fetch-main"]
    if (root / QUICK_BUILD).is_file():
        return [f"{PYTHON} {QUICK_BUILD} --compiler-too --level {QUICK_LEVEL}", f"cp -L rattle/build/incremental/{QUICK_LEVEL}/rattle rattle/build/rattle"]
    return [f"{PYTHON} tools/ci/compiler.py fetch-main --rev {base[:12]}", "(cd rattle && ./bootstrap.sh build/rattle)"]


def prepare_compiler(root, base, own, call=subprocess.call):
    """Puts a compiler that has all of this checkout's sources at rattle/build/rattle, or stops. A note beside it says what it was made
    from and who put it there, so the next run asks nothing. A compiler that the user built is never deleted or overwritten, even when
    the flag that named it is missing the next time."""
    target, note = root / "rattle/build/rattle", root / "rattle/build/rattle.red.json"
    now = inputs_now(root)
    try:
        known = json.loads(note.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    present = compiler.sha256_of(target) if target.is_file() else None
    same = present is not None and known.get("sha256") == present
    # Only a note this script wrote as "script" may be removed; an older note without `by` is treated like a user's.
    ours = same and known.get("by") == "script"
    if same and known.get("inputs") == now:
        print(f"compiler: {clean(str(known.get('what')))} (checked earlier)", flush=True)
        return
    inputs, sentence = compiler_note(root, edited_since(root, base) if base else None)

    def keep(what, by):
        note.write_text(json.dumps({"inputs": now, "sha256": compiler.sha256_of(target), "what": what, "by": by}), encoding="utf-8")
        print(f"compiler: {clean(what)}", flush=True)

    if own:
        if not target.is_file():
            raise Stop("There is no compiler at rattle/build/rattle: build it with (cd rattle && ./bootstrap.sh build/rattle).")
        late = [p for p in inputs or [] if (root / p).is_file() and (root / p).stat().st_mtime > target.stat().st_mtime]
        if late:
            raise Stop(f"rattle/build/rattle is older than {late[0]}, so it can't contain it: build it again.")
        return keep("your own, at rattle/build/rattle", "user")
    if inputs is None:
        raise Stop(sentence + " Then add --own-compiler.")
    if ours:
        target.unlink()     # Put there by this script for other sources.
        present = None
    if present:
        who = "which you put there" if known.get("by") == "user" else "that this script did not put there"
        raise Stop(f"rattle/build/rattle is a compiler {who}: move it away, or, if it contains the change, add --own-compiler.")
    if not inputs:
        if call([sys.executable, "tools/ci/compiler.py", "fetch-main"], cwd=root):
            raise Stop("Main's compiler for these sources could not be put in place (the reason is above; main keeps one for a day): merge main and try "
                       "again, move rattle/build/rattle away if one is there, or build one with bootstrap.sh and add --own-compiler.")
        return keep("main's, for exactly these sources", "script")
    if not (root / QUICK_BUILD).is_file():
        raise Stop(sentence)
    if call([sys.executable, QUICK_BUILD, "--compiler-too", "--level", QUICK_LEVEL], cwd=root):
        raise Stop("The compiler with the change does not build (the reason is above), so no test can run with it: that is the first thing to repair.")
    shutil.copy2(root / f"rattle/build/incremental/{QUICK_LEVEL}/rattle", target)
    keep(f"built from this checkout by {QUICK_BUILD}", "script")


# ---- Repeating

def can_run():
    return platform.system() == "Linux" and platform.machine() == "x86_64"


def state_file(root):
    return root / (git(root, "rev-parse", "--git-path", "red.json") or ".git/red.json").strip()


def save(root, state):
    state_file(root).write_text(json.dumps(state, indent=1), encoding="utf-8")


def repeat(root, state, own, call=subprocess.call):
    """Runs what is left of the failures and keeps what fails again. Returns the exit status."""
    failures = [Failure(**f) for f in state["left"]]
    base = base_of(root, state.get("base"))
    passed = {}
    for command in commands(failures, root):
        if command.needs_compiler:
            prepare_compiler(root, base, own, call)
        print(f"+ {clean(command.text())}", flush=True)
        try:
            good = call([sys.executable if x == PYTHON else x for x in command.argv], cwd=root / command.cwd) == 0
        except FileNotFoundError:
            raise Stop(f"`{command.argv[0]}` is not installed here, so this can't run: {clean(command.text())}") from None
        if command.trial:
            print("Note: that was a `.dev` target, a trial: it runs the theorem step only and does not link the proofs, check the starts of "
                  "statics or assemble machine code. Only a build checks the rest and gives the verdict.", flush=True)
        for name in command.failures:
            passed[name] = passed.get(name, True) and good
    skipped = unrepeated(failures, root)
    left = [f for f in failures if f in skipped or not passed.get(f.name)]
    save(root, {**state, "left": [asdict(f) for f in left]})
    show_unrepeated(skipped)
    failing = [f for f in left if f not in skipped]
    if failing:
        print(f"\n{len(failing)} of {len(failures)} still fail: " + "; ".join(clean(f.title()) for f in failing[:5]) + "\nEdit, then: python3 tools/ci/red.py --again")
    if left:
        return 1
    return finish(root, state, base, call)


def finish(root, state, base, call=subprocess.call):
    """All failures pass: now what the edits reach, compared with the commit that CI tested."""
    since = state.get("sha") if state.get("sha") and git(root, "cat-file", "-e", state["sha"] + "^{commit}") is not None else base
    edits = edited_since(root, since) if since else []
    if not edits:
        print("\nAll of them pass here and nothing was edited: the failure does not repeat on this machine. CI tests your commit merged into main, so merge "
              "main and repeat; if it still passes, run the job again on GitHub.")
        return 0
    argv = [PYTHON, "tools/ci/bazel_select.py", "local", "--base", since, "--run"]
    inputs = [p for p in edits if compiler.is_input(p)]
    print(f"\nAll of them pass now. What the {len(edits)} edited file(s) reach comes next.", flush=True)
    if inputs:
        print(f"{clean(inputs[0])} is built into the compiler, so that is nearly every test, for hours: leave it to CI, or run\n  "
              f"{clean(shlex.join(argv))}")
    else:
        print(f"+ {clean(shlex.join(argv))}", flush=True)
        if call([sys.executable, *argv[1:]], cwd=root):
            print("\nThe edit breaks something else (above). Edit, then run that line again.")
            return 1
    print("Then commit, and before you push: python3 tools/check.py")
    return 0


def stands_at(root, sha, number, base_sha, repo):
    """What keeps this checkout from being what CI tested, or None: (is that a reason not to run, a sentence)."""
    if git(root, "merge-base", "--is-ancestor", sha, "HEAD") is None:
        ref = f"pull/{number}/head" if number else sha
        return True, f"This checkout does not contain the tested commit {sha[:9]}: git fetch https://github.com/{repo} {ref} && git switch --detach FETCH_HEAD"
    if base_sha and git(root, "merge-base", "--is-ancestor", base_sha, "HEAD") is None:
        return False, f"CI tested the commit merged into main at {base_sha[:9]}, which this checkout lacks: if a failure does not repeat here, merge main first."
    return None


# ---- The report

def short(text, width=170):
    return text if len(text) <= width else text[:width] + " ..."


def show(reading):
    for n, f in enumerate(reading.failures, 1):
        print(f"\n{n}. {clean(f.title())}")
        for line in f.why:
            print(f"     {short(clean(line.strip()))}")
        jobs = [clean(j) for j in f.jobs if j != f.name]
        if jobs:
            print(f"   in {jobs[0]}" + (f" and {len(jobs) - 1} more jobs" if len(jobs) > 1 else ""))
    if reading.unbuilt:
        print(f"\nNot run because of that: {clean(', '.join(reading.unbuilt[:5]))}{' and others' if len(reading.unbuilt) >= 5 else ''}")
    for label, how in reading.flaky.items():
        print(f"\nNot why the run is red: {clean(label)} is flaky ({clean(how)}); it passed when CI tried again.")


def show_commands(root, found, base, changed):
    if not found:
        return
    print("\nRepeat only this:")
    if any(c.needs_compiler for c in found):
        inputs, sentence = compiler_note(root, changed)
        print(f"  # {clean(sentence)}")
        for line in compiler_commands(root, base, inputs):
            print(f"  {clean(line)}")
    for command in found:
        print(f"  {clean(command.text())}")


def report(root, gh, word, options, clock=time.monotonic):
    start = clock()
    branch = (git(root, "branch", "--show-current") or "").strip()
    runs, only, asked = runs_of(gh, word, branch)
    with ThreadPoolExecutor(12) as pool:
        listed = [[only]] if only else pool.map(lambda r: gh.pages(f"actions/runs/{int(r['id'])}/jobs", "jobs", 5), runs)
        listed = list(zip(runs, listed))
        red = [(run, [j for j in jobs if j["conclusion"] in RED]) for run, jobs in listed]
        open_jobs = sum(j["status"] != "completed" for _, jobs in listed for j in jobs)
        for run, jobs in listed:
            if run["conclusion"] in RED and not jobs:
                print(f"{clean(run['name'])}, run {run['id']}: failed without starting a job. GitHub says why only on its page: "
                      f"{clean(run['html_url'])}")
        red = [(run, jobs) for run, jobs in red if jobs]
        if not red:
            waiting = open_jobs or any(r["status"] != "completed" for r in runs)
            failed = any(r["conclusion"] in RED for r in runs)
            cancelled = sum(r["conclusion"] == "cancelled" for r in runs)
            if failed:
                return 1
            tested = any(r["conclusion"] == "success" for r in runs) or any(
                j["status"] == "completed" and j["conclusion"] == "success" for _, jobs in listed for j in jobs)
            if tested:
                print(f"Nothing is red in {clean(asked)}" + (f"; {open_jobs} job(s) still run" if waiting else "")
                      + (f"; {cancelled} run(s) were cancelled, by a newer push or by hand" if cancelled else "") + ".")
                return 0
            approval = sum(r["conclusion"] == "action_required" for r in runs)
            reasons = []
            if approval:
                reasons.append(f"{approval} run(s) wait for a maintainer's approval")
            if waiting:
                reasons.append(f"{open_jobs or sum(r['status'] != 'completed' for r in runs)} job(s) or run(s) still run")
            if cancelled:
                reasons.append(f"{cancelled} run(s) were cancelled, by a newer push or by hand")
            rest = sum(r["status"] == "completed" and r["conclusion"] not in ("success", "cancelled", "action_required")
                       for r in runs)
            if rest:
                reasons.append(f"{rest} run(s) ended without a result")
            print(f"Nothing was tested in {clean(asked)}: " + "; ".join(reasons or ["no run has a result yet"]) + ".")
            return 2
        run = max(red, key=lambda x: len(x[1]))[0]
        change = pool.submit(change_of, gh, run)
        readings = {}
        for one, jobs in red:
            others = [j for j in jobs if j["name"] != "ci-ok"]
            readings[one["id"]] = joined(readings_of(gh, others or jobs, pool))
        whole = joined(readings.values())
        number, changed, target = change.result()
        print(f"Commit {run['head_sha'][:9]}" + (f" of pull request #{number}" if number else "") + ": "
              + ", ".join(f"run {r['id']} ({clean(r['name'])}) has {len(j)} red job(s)" for r, j in red)
              + (f", and {open_jobs} job(s) still run" if open_jobs else "") + f". [{clock() - start:.0f} s]")
        if number and target != "main":
            print(f"It goes into {clean(target)} and not into main: ci-ok stays red until that is changed.")
        show(whole)
        sys.stdout.flush()

        found = commands(whole.failures, root, options.run)
        merged_into = whole.merge[1] if whole.merge else None
        base = base_of(root, merged_into)
        stand = stands_at(root, run["head_sha"], number, merged_into, gh.repo)
        if found and stand:
            print(f"\n{clean(stand[1])}")
        show_commands(root, found, base, changed if stand and stand[0] or not base else edited_since(root, base))
        show_unrepeated(unrepeated(whole.failures, root))
        sys.stdout.flush()

        others = None
        if found and not options.no_compare:
            try:
                others = elsewhere(gh, run, whole.failures, pool, target)
            except Stop as why:
                print(f"\n(Not compared with other runs: {clean(why)})")
    print(f"\nWhose fault: [{clock() - start:.0f} s]")
    verdicts = [judge(f, changed, others, target) for f in whole.failures]
    for n, (who, why, how_many) in enumerate(group_verdicts(verdicts), 1):
        print(f"  {n}. {clean(who)}: {clean(why)}" + (f" (the same verdict for {how_many} failures)" if how_many > 1 else ""))
    if any(who == "the base" for who, _ in verdicts):
        print("  A fault of the base is not yours to repair here: merge main once it is mended there, or say so in the pull request.")
    left = [asdict(f) for f, (who, _) in zip(whole.failures, verdicts) if f.kind not in ("gate", "machine", "other")]
    if not left:
        print("\nNothing to repeat at home.")
        return 1
    state = {"run": run["id"], "sha": run["head_sha"], "base": merged_into, "left": left}
    if not options.run:
        if not (stand and stand[0]):
            save(root, state)
            print("\nAll of it at once: python3 tools/ci/red.py --again" + ("" if can_run() else " (on x86-64 Linux)"))
        return 1
    if not can_run():
        raise Stop("Rattle's compiler runs only on x86-64 Linux: run the commands above there.")
    if stand and stand[0]:
        raise Stop(stand[1])
    save(root, state)
    print()
    return repeat(root, state, options.own_compiler)


def from_log(root, path, options):
    """The report on a saved log: the change is what this checkout changes, and other runs can't be asked."""
    try:
        whole = joined([read(Path(path).read_text(encoding="utf-8", errors="replace"), Path(path).stem)])
    except OSError as why:
        raise Stop(f"{path} can't be read: {why.strerror}.") from None
    show(whole)
    found = commands(whole.failures, root, options.run)
    merged_into = whole.merge[1] if whole.merge else None
    base = base_of(root, merged_into)
    changed = edited_since(root, base) if base else None
    show_commands(root, found, base, changed)
    show_unrepeated(unrepeated(whole.failures, root))
    print("\nWhose fault (from this checkout alone):")
    for n, f in enumerate(whole.failures, 1):
        who, why = judge(f, changed or [], None)
        print(f"  {n}. {clean(who)}: {clean(why)}")
    if not found:
        return 1
    save(root, {"run": None, "sha": whole.merge[0] if whole.merge else None, "base": merged_into, "left": [asdict(f) for f in whole.failures
                if f.kind not in ("gate", "machine", "other")]})
    return repeat(root, json.loads(state_file(root).read_text(encoding="utf-8")), options.own_compiler) if options.run and can_run() else 1


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="?", help="a run, a job, a pull request, a commit, or the address of one (default: the newest finished run of this branch)")
    ap.add_argument("--run", action="store_true", help="repeat the failures in this checkout: runs that commit's code on this "
                                                        "machine (x86-64 Linux)")
    ap.add_argument("--again", action="store_true", help="repeat what still failed the last time, and then what the edits reach; needs no network")
    ap.add_argument("--own-compiler", action="store_true", help="rattle/build/rattle is built from this checkout: use it")
    ap.add_argument("--no-compare", action="store_true", help="don't look for the same failure in other runs (a few seconds)")
    ap.add_argument("--log", metavar="FILE", help="read this saved log instead of asking GitHub")
    ap.add_argument("--repo", default=REPO, help="OWNER/NAME (default: %(default)s)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        if a.again:
            try:
                state = json.loads(state_file(ROOT).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise Stop("There is no earlier failure to repeat: first run this script on a red run.") from None
            if not can_run():
                raise Stop("Rattle's compiler runs only on x86-64 Linux: run this there.")
            return repeat(ROOT, state, a.own_compiler)
        if a.log:
            return from_log(ROOT, a.log, a)
        if not compiler.REPO.match(a.repo):
            raise Stop("--repo wants OWNER/NAME.")
        return report(ROOT, GitHub(a.repo), a.what, a)
    except Stop as why:
        print(f"red: {clean(str(why))}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
