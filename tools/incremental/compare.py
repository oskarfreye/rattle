#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Compare what build.py makes, on top of all that it made before, with a clean build of the same sources by bootstrap/steps.sh.

    python3 tools/incremental/compare.py --compiler FILE                         # this checkout as it is
    python3 tools/incremental/compare.py --compiler FILE --commits OLD..NEW      # each commit of main in between that touches them
    python3 tools/incremental/compare.py ... --level O3 --level dev --level without-prover

This is the main test of build.py, and too long for CI: at the dev level about half a minute for each state, at O3 two minutes on 8 threads,
and minutes more where AnTT's image has to be built. It compares the interfaces, the bodies and the object of every crate, the compiler and
the library that the compiler builds, byte for byte, but for one list in dev objects (`code_of`). Both sides start from the same compiler and link
the same image.

The commits are checked out in a worktree in the store's folder, so this checkout stays as it is. Exit status: 0 all the same,
1 something differs or failed, 2 could not start.
"""
import argparse
import filecmp
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import build as tool
import given as compilers
from crates import RATTLE, WITHOUT_PROVER, Failed, GenerateStep, environment, name_of
from sources import Changed
from store import File, NotAStore, Store

LEVELS = ("dev", "O3", "without-prover")
CLEAN_ENDINGS = {"interface": "interface", "layouts": "codegen-interface", "bodies": "bodies", "object": "object"}

# The whole build with functions of steps.sh. $1 is the given compiler, $2 the image and $3 the level.
CLEAN = """
set -euo pipefail
source bootstrap/steps.sh
generate_sources
mkdir -p build/clean build/std
case $3 in
  dev) optimize "$1" build/clean ;;
  O3) optimize "$1" build/clean -O3 --profile compiler/cli/rattle/profile.txt ;;
  *)
    compile "$1" build/clean compiler/cli/bootstrap bodies
    for crate in $(crates compiler/cli/bootstrap); do optimize_crate "$1" build/clean "$crate"; done ;;
esac
if [ "$3" = without-prover ]; then
  link "$1" build/clean bootstrap
  new=$PWD/build/clean/bootstrap
  # As `compile`, but the library alone, and with the new compiler.
  compile "$new" build/std library/std
else
  link "$1" build/clean rattle --image "$2"
  RATTLE=$PWD/build/clean/rattle bash bootstrap/release/make-std.sh "$PWD" build/std
fi
"""


def clean_build(root, given, build, level, folder):
    """Builds in a folder that has links to the checkout and a build/ of its own, with nothing in it."""
    for link in GenerateStep.LINKS:
        (folder / link).parent.mkdir(parents=True, exist_ok=True)
        (folder / link).symlink_to(Path(root, link))
    programs = folder / "rattle/build/cargo/release"
    programs.mkdir(parents=True)
    antt = next(step for step in build.steps if step.kind == "antt")
    (programs / "antt").symlink_to(antt.results["antt"].path)
    image = build.image.results["image"].path if build.image else ""
    done = subprocess.run(["bash", "-c", CLEAN, "clean", given.file.path, image, level], cwd=folder / "rattle",
                          env={**environment(), **dict(build.variables)}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, check=False)
    if done.returncode:
        raise Failed("the clean build failed:\n" + "\n".join(done.stdout.decode("utf-8", "replace").splitlines()[-30:]))
    return folder / "rattle/build"


def pairs(build, clean, level):
    """(name, file of build.py, file of the clean build) for all that both make."""
    fronts = (("interface", "interface"), ("layouts", "layouts"))
    for crate in build.crates.order:
        for role, ending in fronts:
            yield f"{role} of {crate}", build.plan.fronts[crate].results[role], clean / f"clean/{name_of(crate)}.{CLEAN_ENDINGS[ending]}"
        yield f"bodies of {crate}", build.plan.bodies[crate].results["bodies"], clean / f"clean/{name_of(crate)}.bodies"
        yield f"object of {crate}", build.plan.objects[crate].results["object"], clean / f"clean/{name_of(crate)}.object"
    program = WITHOUT_PROVER if level == "without-prover" else RATTLE
    yield "the compiler", build.compiler_file(), clean / f"clean/{name_of(program)}"
    for crate in build.std.crates.order:
        name = name_of(crate)
        if level == "without-prover":
            for role in ("interface", "layouts", "object"):
                made = build.std.objects if role == "object" else build.std.fronts
                yield f"the library's {role} of {name}", made[crate].results[role], clean / f"std/{name}.{CLEAN_ENDINGS[role]}"
            continue
        for made, roles in ((build.std.fronts, {"interface": "rti", "layouts": "rtc"}), (build.std.bodies, {"bodies": "rtb", "exports": "rtg"}),
                            (build.std.objects, {"object": "rto"})):
            for role, ending in roles.items():
                yield f"the library's {role} of {name}", made[crate].results[role], clean / f"std/{name}.{ending}"


def code_of(path):
    """An object without its list of the files that it was made from. At the dev level that list differs, and only it: steps.sh gives an
    object the bodies of the crates below, and build.py what they export. The file is a line, the length of the list, the list and the code."""
    head, newline, rest = Path(path).read_bytes().partition(b"\n")
    if not re.fullmatch(rb"rattle [0-9a-f]{16} object", head) or not newline:
        raise Failed(f"{path} is no object: compiler/cli/src/header.rt writes another header now")
    return head, rest[8 + int.from_bytes(rest[:8], "little"):]


def is_same(name, ours, theirs, level):
    if filecmp.cmp(ours, theirs, shallow=False):
        return True
    return level != "O3" and name.startswith("object of ") and code_of(ours) == code_of(theirs)


def build_state(root, store, given, level, jobs):
    """What build.py makes of the checkout, whatever it takes from before."""
    for _ in range(tool.ROUNDS):
        try:
            build = tool.Build(root, store, given, "dev" if level == "without-prover" else level, level == "without-prover")
            runner = tool.Runner(store, jobs)
            runner.run(build.steps)
            return build, runner
        except Changed:
            continue
    raise Failed("the sources change all the time")


def compare(root, store, given, level, jobs):
    """Returns (what differs, how many files were compared, steps run, steps in all, seconds of each side)."""
    start = time.monotonic()
    build, runner = build_state(root, store, given, level, jobs)
    quick = time.monotonic() - start
    with tempfile.TemporaryDirectory(dir=store.tmp) as folder:
        start = time.monotonic()
        clean = clean_build(root, given, build, level, Path(folder))
        slow = time.monotonic() - start
        differing, count = [], 0
        for name, ours, theirs in pairs(build, clean, level):
            count += 1
            if not is_same(name, ours.path, theirs, level):
                differing.append(name)
    return differing, count, len(runner.ran), len(runner.ran) + runner.kept, quick, slow


class Report:
    def __init__(self):
        self.bad = 0

    def state(self, label, root, store, given, levels, jobs):
        for level in levels:
            try:
                differing, count, ran, steps, quick, slow = compare(root, store, given, level, jobs)
            except Failed as error:
                self.bad += 1
                print(f"FAILED     {label:34} {level:14} {str(error).strip()[-1500:]}", flush=True)
                continue
            if differing:
                self.bad += 1
            answer = f"DIFFERENT ({len(differing)}: {', '.join(differing[:4])})" if differing else f"same bytes in {count} files"
            print(f"{'DIFFERENT' if differing else 'ok':10} {label:34} {level:14} {ran:4} of {steps} steps, {quick:6.1f} s; clean {slow:6.1f} s; {answer}", flush=True)


def git(root, *words):
    subprocess.run(["git", "-c", "advice.detachedHead=false", *words], cwd=root, check=True, stdout=subprocess.DEVNULL)


class Worktree:
    """A worktree of this repository in the store's folder, which is removed at the end."""

    def __init__(self, store):
        self.path = Path(tempfile.mkdtemp(prefix="compare.", dir=store.folder))
        self.path.rmdir()

    def __enter__(self):
        git(tool.ROOT, "worktree", "add", "--quiet", "--detach", str(self.path), "HEAD")
        return self

    def __exit__(self, *_):
        subprocess.run(["git", "worktree", "remove", "--force", str(self.path)], cwd=tool.ROOT, check=False)
        shutil.rmtree(self.path, ignore_errors=True)

    def go_to(self, commit):
        git(self.path, "checkout", "--quiet", "--force", "--detach", commit)
        git(self.path, "clean", "--quiet", "-fd")


def commits_of(text):
    if ".." not in text:
        return [text]
    done = subprocess.run(["git", "rev-list", "--first-parent", "--reverse", text, "--", "rattle/compiler", "rattle/library"], cwd=tool.ROOT,
                          stdout=subprocess.PIPE, text=True, check=True)
    return done.stdout.split()


def main(words):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--compiler", metavar="FILE", help="the finished compiler that both sides start from (default: as build.py finds it)")
    parser.add_argument("--commits", metavar="OLD..NEW", action="append", default=[], help="or one commit; may be repeated, and is done in that order")
    parser.add_argument("--level", choices=LEVELS, action="append")
    parser.add_argument("--jobs", type=int, default=len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else 1)
    parser.add_argument("--store", type=Path, default=tool.default_store())
    parser.add_argument("--disk-limit", type=float, metavar="GIB", default=tool.DISK_LIMIT)
    options = parser.parse_args(words)
    levels, report = options.level or ["dev"], Report()
    try:
        store = Store(options.store)
    except NotAStore as error:
        print(error, file=sys.stderr)
        return 2
    try:
        given = compilers.find(tool.ROOT, store, tool.say, options.compiler)
        # The seed stays outside what shrink may remove: a long comparison must not lose the compiler it started from.
        seed = store.folder / "compare-seed"
        shutil.copyfile(given.file.path, seed)
        os.chmod(seed, 0o755)  # copyfile leaves the mode behind, and the seed is run.
        given.file = File(str(seed), given.file.sha)
        if not options.commits:
            report.state("this checkout", tool.ROOT, store, given, levels, options.jobs)
        else:
            chosen = [it for text in options.commits for it in commits_of(text)]
            if not chosen:
                print("no commits to check: the selection names none that touch rattle/compiler or rattle/library", file=sys.stderr)
                return 2
            with Worktree(store) as tree:
                for commit in chosen:
                    tree.go_to(commit)
                    report.state(commit[:12], tree.path, store, given, levels, options.jobs)
                    store.shrink(options.disk_limit * tool.GIB)
    except (Failed, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 2
    finally:
        store.shrink(options.disk_limit * tool.GIB)
        store.close()
    print(f"{report.bad} differ or failed" if report.bad else "all the same")
    return 1 if report.bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
