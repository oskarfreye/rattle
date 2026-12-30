# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Finds a finished compiler to start from, and says how well it fits the checkout.

What a compiler was built from is in what `rattle --version` prints. One that says nothing cannot be judged, so it is used
only if `--compiler` names it, or when it is what was downloaded: the seed that CI starts from is such a compiler, and it
still builds the rest, with the fit check saying it cannot tell. One that was built from changed sources is used only if
`--compiler` names it.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

from crates import Failed, environment
from store import File, key_of, sha256_of

sys.path.append(str(Path(__file__).resolve().parents[1] / "ci"))
from compiler import COMMIT, changed_inputs, version_of  # noqa: E402

COMPILER_PY = Path(__file__).resolve().parents[1] / "ci" / "compiler.py"
# What counts as a commit that touches the compiler or the library, for the distance and the download. The fit check reads
# `is_input` instead: it takes the `specs` and the tests that are modules of the compiler, and the `third_party` folders
# that many compiler sources are links into, which these pathspecs leave out.
COMPILER_PATHS = ("rattle/compiler", "rattle/logic", "rattle/bazel", "rattle/bootstrap", "rattle/bootstrap.sh", "antt", "x86-model",
                  ":(exclude)rattle/compiler/**/tests/**", ":(exclude)rattle/compiler/**/proofs/**", ":(exclude)rattle/compiler/**/specs/**",
                  ":(exclude)antt/docs/**", ":(exclude)antt/mathlib/**", ":(exclude)**/*.md")
SOURCE_PATHS = (*COMPILER_PATHS, "rattle/library")
# How many commits of main to ask for: each keeps its compiler for a day only.
TRIES = 5


class NoCompiler(Failed):
    """There is no compiler to start from, so the build cannot start; the README says that ends with status 2."""


def git(root, *words):
    """What git prints, or None if it fails, as where there is no git or no such commit."""
    try:
        done = subprocess.run(["git", *words], cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", check=False)
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


class Given:
    """A finished compiler. `distance` is how many commits that touch its sources lie between it and the checkout, if git knows."""

    def __init__(self, path, place, commit, distance=None, is_ancestor=False):
        self.path, self.place, self.commit = Path(path), place, commit
        self.distance, self.is_ancestor = distance, is_ancestor
        self.file = None

    def rank(self):
        return (not self.is_ancestor, self.distance is None, self.distance or 0)

    def describe(self):
        text = f"{self.path} ({self.place}), built from {self.commit[:12] if self.commit and COMMIT.match(self.commit) else (self.commit or 'an unknown source')}"
        if self.commit is None:
            return text + ". It says nothing about what it was built from, so nothing says whether it fits these sources"
        if self.distance is None:
            return text + ". This repository doesn't know that commit, so nothing says whether it fits these sources"
        if not self.is_ancestor:
            return text + ", which is not below your commit. It fits only if it knows all that these sources use"
        if self.distance:
            return text + f", {self.distance} commit{'s' * (self.distance != 1)} to the compiler or the library before yours"
        return text + ", the last commit to the compiler or the library before yours"


def runs(path):
    """Whether this is a program that runs here, whatever it says about itself."""
    try:
        subprocess.run([str(path), "--version"], env=environment(), stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return True


def judge(root, path, place, commit):
    given = Given(path, place, commit)
    if commit and COMMIT.match(commit) and git(root, "cat-file", "-e", f"{commit}^{{commit}}") is not None:
        given.is_ancestor = git(root, "merge-base", "--is-ancestor", commit, "HEAD") is not None
        count = git(root, "rev-list", "--count", f"{commit}...HEAD", "--", *SOURCE_PATHS)
        given.distance = int(count) if count else None
    return given


def places(root, store):
    """(path, what it is) of each place where a finished compiler may be."""
    yield Path(root, "rattle/build/rattle"), "this checkout's own"
    for line in (git(root, "worktree", "list", "--porcelain") or "").splitlines():
        if line.startswith("worktree "):
            yield Path(line[len("worktree "):], "rattle/build/rattle"), "another worktree's"
    for path in sorted((store.folder / "given").glob("*/rattle")):
        yield path, "downloaded before"
    homes = [Path.home() / ".rattle"]
    if os.environ.get("RATTLE_HOME"):
        homes.insert(0, Path(os.environ["RATTLE_HOME"]))
    seen_homes = []
    for home in homes:
        if home in seen_homes:
            continue
        seen_homes.append(home)
        for path in (home / "current/rattle", *sorted(home.glob("versions/*/rattle")), *sorted(home.glob("toolchains/*/rattle"))):
            yield path, "an installed release"
    found = shutil.which("rattle")
    if found:
        yield Path(found), "on your PATH"


def found_on_this_machine(root, store, say):
    seen, found = set(), []
    for path, place in places(root, store):
        real = os.path.realpath(path)
        if real in seen or not os.path.isfile(real):
            continue
        seen.add(real)
        commit = version_of(real, environment())
        if commit is None:
            # The seed that download kept says nothing about its version, but download checked that it runs here, so
            # it is a compiler of this machine and is found again rather than downloaded anew each run. Any other
            # compiler that says nothing cannot be judged and is not taken.
            if place == "downloaded before" and runs(real):
                found.append(judge(root, real, place, None))
            continue
        if not COMMIT.match(commit):
            say(f"not taken: {path} says that it was built from `{commit}`, not from a commit; `--compiler` can still name it")
            continue
        found.append(judge(root, real, place, commit))
    return sorted(found, key=Given.rank)


def download(root, store, say):
    """main's compiler for the commit that this work is based on, or for one shortly before; else the one that CI starts from."""
    base = (git(root, "merge-base", "HEAD", "origin/main") or git(root, "rev-parse", "HEAD") or "").strip()
    commits = (git(root, "log", "--first-parent", "--format=%H", "-n", str(TRIES), base, "--", *SOURCE_PATHS) or "").split() if base else []
    tries = [["fetch-main", "--rev", commit] for commit in commits]
    said = ""
    for words in [*tries, ["fetch"]]:
        folder = store.scratch()
        out = folder / "rattle"
        say(f"asking for a finished compiler: compiler.py {' '.join(words)}")
        done = subprocess.run([sys.executable, "-B", str(COMPILER_PY), *words, "--out", str(out)], cwd=root, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", check=False)
        if done.returncode == 0 and out.is_file():
            # The seed that CI starts from is an old release that says nothing about its version. It is still a compiler
            # to build the rest from; it cannot be judged, so the fit check says it cannot tell.
            commit = version_of(out, environment())
            if commit is None and not runs(out):
                said = f"{out} is no compiler that runs on this machine"
                shutil.rmtree(folder, ignore_errors=True)
                continue
            place = store.folder / "given" / sha256_of(out)[:16] / "rattle"
            place.parent.mkdir(parents=True, exist_ok=True)
            os.replace(out, place)
            return judge(root, place, "downloaded", commit)
        said = (done.stdout.strip().splitlines() or [""])[-1]
    raise NoCompiler("no finished compiler is on this machine, and none could be downloaded: " + said)


def find(root, store, say, named=None, offline=False):
    """The compiler to start from, as a file of the store, so that replacing the original doesn't disturb a build."""
    if named:
        path = Path(named).resolve()  # what is judged and run is the same file, whatever the name was
        if not path.is_file():
            raise NoCompiler(f"{named} is no file")
        # A compiler that says nothing is accepted when it is named, as the text at the top of this file says: it cannot
        # be judged, so the fit check says it cannot tell, and the build goes on from it.
        commit = version_of(path, environment())
        if commit is None and not runs(path):
            raise NoCompiler(f"{named} isn't a compiler that runs on this machine")
        given = judge(root, os.path.realpath(path), "named by --compiler", commit)
    else:
        there = found_on_this_machine(root, store, say)
        if there:
            given = there[0]
        elif offline:
            raise NoCompiler("no finished compiler is on this machine. Without --offline, one is downloaded")
        else:
            given = download(root, store, say)
    given.file = keep(store, given.path)
    return given


def keep(store, path):
    sha = sha256_of(path)
    key = key_of(["given", sha])
    kept = store.find(key)
    if kept and kept["compiler"].sha == sha:
        return kept["compiler"]
    scratch = store.scratch()
    copy = scratch / "given.compiler"
    shutil.copyfile(path, copy)
    kept = store.put(key, {"compiler": copy})
    shutil.rmtree(scratch, ignore_errors=True)
    # The file may have been replaced since it was hashed. The copy has a hash of its own, which is what counts.
    return File(kept["compiler"].path, kept["compiler"].sha)


def compiler_changes(root, given):
    """The files of the compiler that differ from those that the given one was built from. None if that can't be told.
    What counts as a file of the compiler is `is_input` (tools/ci/compiler.py), the one rule for it: it takes the
    `third_party` folders that many compiler sources are links into, and the `specs` that are modules of a crate."""
    if given.distance is None:
        return None
    return changed_inputs(root, given.commit)
