#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Build the compiler after an edit in rattle/compiler or rattle/library, only what the edit reaches, and run something with it.

    python3 tools/quick.py                             # the compiler, as a dev build
    python3 tools/quick.py --run FILE.rt               # and compile and run a program with it
    python3 tools/quick.py -- COMMAND [ARG...]         # and run a command, which finds the compiler in $RATTLE
    python3 tools/quick.py --level O3 --run FILE.rt    # the same at O3
    python3 tools/quick.py --without-prover --run ...  # the compiler with no prover, for a fault in the front end
    python3 tools/quick.py --session --run FILE.rt     # the same, kept running: each Enter builds and runs again

One finished compiler builds the crates of the checkout, in one step. Everything is kept under a hash of the files of the checkout
that the step reads, so an undone edit or a change of branch costs nothing twice, and a kept result never goes out of date. AnTT's
image is kept the same way.

What this makes is no fixed point, and it proves nothing. rattle/bootstrap.sh stays the check before a release. Needs x86-64
Linux, and Rust the first time that AnTT has to be built. Exit status: that of the program or command, or else 0 built, 1 failed, 2 could
not start. README.md says more. Standard library only.
"""
import argparse
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import given as compilers
from antt import ImageStep, ProgramStep
from crates import (GENERATED, LEVELS, LIBRARY, LISTINGS, LOGIC_HASHES, PROFILE, RATTLE, SOURCE_HASH, STD, WITHOUT_PROVER, Computed, Crates, Failed,
                    GenerateStep, Of, Plan, SourceHashStep, environment, folder_of, name_of)
from sources import Changed, Reader, Sources
from store import File, Lock, NotAStore, Store, key_of, sha256_of

ROOT = Path(__file__).resolve().parents[2]
GIB = 1 << 30
DISK_LIMIT = 6
# How often a build starts again because a source was saved while it ran.
ROUNDS = 5


def say(text):
    print(f"build: {text}", file=sys.stderr, flush=True)


def default_store():
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(os.environ.get("RATTLE_BUILD_STORE") or Path(cache, "rattle", "incremental"))


class Runner:
    """Runs steps, each when all that it needs is there, and takes from the store what was made before."""

    def __init__(self, store, jobs):
        self.store, self.jobs = store, jobs
        self.ran, self.kept, self.reused = [], 0, []

    def run(self, steps):
        """Every step gets its results. Raises Failed with what the failed steps printed, or Changed."""
        waiting, running, done = list(steps), set(), set()
        errors, changed, turn = {}, [], threading.Condition()

        def work():
            while True:
                with turn:
                    while True:
                        if errors or changed or not waiting:
                            return
                        step = next((it for it in waiting if all(need in done for need in it.needs)), None)
                        if step:
                            break
                        if not running:
                            raise AssertionError("steps wait for each other")
                        turn.wait()
                    waiting.remove(step)
                    running.add(step)
                try:
                    self._one(step)
                except Changed as error:
                    with turn:
                        changed.append(error)
                except Exception as error:  # noqa: BLE001 (it is raised again below, in the thread that asked)
                    with turn:
                        errors[step] = error
                with turn:
                    running.discard(step)
                    done.add(step)
                    turn.notify_all()

        threads = [threading.Thread(target=work, daemon=True) for _ in range(min(self.jobs, len(waiting)))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if changed:
            raise changed[0]
        if errors:
            others = [error for error in errors.values() if not isinstance(error, Failed)]
            if others:
                raise others[0]
            raise Failed("\n\n".join(dict.fromkeys(str(errors[step]) for step in steps if step in errors)))

    def _one(self, step):
        key = step.key()
        step.results = self.store.find(key)
        if step.results:
            self.kept += 1
            self.reused.append(step)
            return
        scratch, start = self.store.scratch(), time.monotonic()
        try:
            written = step.run(scratch)
            # The key says what the sources held when they were read. Only if they still do is this the result for it.
            if step.sources:
                step.sources.check()
            seconds = time.monotonic() - start
            step.results = self.store.put(key, written, seconds)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        self.ran.append((step, seconds))


class Build:
    """All that one build of the checkout makes."""

    def __init__(self, root, store, given, level, without_prover=False, with_std=True):
        self.root, self.rattle, self.store, self.given = Path(root), Path(root, "rattle"), store, given
        self.level, self.without_prover = level, without_prover
        self.reader = Reader()
        self.variables = variables()
        self.steps, self.image = [], None
        self._add_compiler()
        self.std = self._add_std() if with_std else None

    def _sources(self, crates):
        found = {}
        for crate in crates.order:
            if crate not in GENERATED:
                folder = os.path.dirname(crates.root(crate))
                found[crate] = Sources(self.reader).add_folder(self.rattle / folder, folder)
        return found

    def _add_compiler(self):
        whole = Crates(self.rattle, RATTLE)  # The source hash covers the prover too, whichever compiler is built.
        self.sources = self._sources(whole)
        self.sources[PROFILE] = Sources(self.reader).add_file(self.rattle / PROFILE, PROFILE)
        program = WITHOUT_PROVER if self.without_prover else RATTLE
        self.crates = Crates(self.rattle, program) if self.without_prover else whole
        for crate in self.crates.order:
            if crate not in GENERATED and crate not in self.sources:
                self.sources.update(self._sources(self.crates))
                break

        cargo = self.store.folder / "cargo"
        antt = ProgramStep(self.root, self.reader, cargo, say)
        generate = GenerateStep(self.root, self.reader, Of(antt, "antt"))
        listings, logic = Of(generate, "listings"), Of(generate, "logic-hashes")
        source_hash = SourceHashStep(whole, self.sources, listings, logic)
        generated = {LISTINGS: Computed(generate, "listings", LISTINGS), LOGIC_HASHES: Computed(generate, "logic-hashes", LOGIC_HASHES),
                     SOURCE_HASH: Computed(source_hash, "source", SOURCE_HASH)}
        plan = Plan(self.crates, self.sources, self.given.file, self.level, generated, self.variables)
        self.steps += [antt, generate, source_hash, *plan.steps]
        self.plan = plan
        if self.without_prover:
            self.link = plan.link(program)
            self.steps.append(self.link)
        else:
            shims = plan.step("shims", "compiler/antt", plan.source_words("compiler/antt"), ["shims"], self.sources["compiler/antt"])
            objects = sorted(self.crates.order, key=lambda crate: f"{name_of(crate)}.object".encode())
            imports = plan.step("imports", program, [Of(plan.objects[it], "object") for it in objects], ["imports"])
            self.image = ImageStep(self.root, self.reader, cargo, say, Of(shims, "shims"), Of(imports, "imports"))
            self.link = plan.link(program, Of(self.image, "image"))
            self.steps += [shims, imports, self.image, self.link]
        self.compiler = Of(self.link, "program")

    def _add_std(self):
        crates = Crates(self.rattle, STD)
        level = "baseline" if self.without_prover else "O3"  # That compiler has no optimizer. Else as `rattle build` expects it.
        # The contracts.jsonl of a release is written by a compiler that has the `contract-list` step; the one without the
        # prover has no such step, so its library has no contracts.jsonl.
        plan = Plan(crates, self.sources, self.compiler, level, {}, (), own_std=True, contracts=not self.without_prover)
        self.steps += plan.steps
        return plan

    def compiler_file(self):
        return self.compiler.file()

    def source_hashes(self):
        """Every input file read by any step, by name, with its content hash."""
        found = {}
        for step in self.steps:
            if step.sources:
                for name, digest in sorted(step.sources.parts()):
                    if digest is not None:
                        found.setdefault(name, digest)
        return found

    def source_key(self):
        return key_of(["quick-sources", sorted(self.source_hashes().items())])

    def build_key(self):
        return key_of(["quick-build-1", self.level, self.without_prover, self.source_key(), self.given.file.sha, list(self.variables)])


def git_text(root, *words):
    try:
        done = subprocess.run(["git", *words], cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=False)
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def manifest(build, runner, options, given, link, seconds, fit):
    """What other tools read: the compiler, the sources it was built from, and how it was made."""
    compiler = Path(link, "rattle")
    reused = _count_kinds(runner.reused)
    built = _count_kinds(step for step, _ in runner.ran)
    changed = fit["changed"]
    image = None
    if build.image:
        spent = any(step is build.image for step, _ in runner.ran)
        image = {"path": build.image.results["image"].path, "sha256": build.image.results["image"].sha,
                 "key": build.image.key(), "built": spent, "reused": not spent}
    return {
        "schema": 1,
        "note": "One step from a given finished compiler: no fixed point, and no proof. rattle/bootstrap.sh stays the check before a release.",
        "level": build.level,
        "without_prover": build.without_prover,
        "compiler": {"path": str(compiler), "sha256": sha256_of(compiler) if compiler.is_file() else None},
        "sources": {
            "key": build.source_key(),
            "git_commit": (git_text(build.root, "rev-parse", "HEAD") or "").strip() or None,
            "git_dirty": bool((git_text(build.root, "status", "--porcelain", "--untracked-files=all", "--", "rattle/compiler", "rattle/library",
                                                "rattle/logic", "rattle/bazel", "rattle/bootstrap", "rattle/bootstrap.sh", "rattle/antt",
                                                "rattle/reference", "rattle/third_party", "x86-model", "antt") or "").strip()),
            "fits_given": fit["fits"],
            "changed_from_given": changed,
        },
        "key": build.build_key(),
        "given": {"path": str(given.path), "sha256": given.file.sha, "place": given.place, "commit": given.commit,
                  "distance": given.distance, "is_ancestor": given.is_ancestor, "description": given.describe()},
        "image": image,
        "std": {"path": str(Path(link, "std")), "key": key_of(["quick-std-1", build.build_key(), build.std.level])} if build.std else None,
        "reused": {"steps": len(runner.reused), "by_kind": reused},
        "built": {"steps": len(runner.ran), "by_kind": built,
                  "items": [{"step": step.name, "kind": step.kind, "crate": step.crate, "seconds": round(spent, 3)} for step, spent in runner.ran]},
        "result": str(link),
        "seconds": round(seconds, 2),
        "options": {"run": getattr(options, "run", None), "command": getattr(options, "command", None)},
    }


def _count_kinds(steps):
    counts = {}
    for step in steps:
        counts[step.kind] = counts.get(step.kind, 0) + 1
    return dict(sorted(counts.items()))


def variables():
    """What `rattle --version` says. A fixed commit lets commits that leave the compiler's sources alone share it, and all that it makes."""
    version = os.environ.get("RATTLE_VERSION") or "dev build"
    return (("RATTLE_VERSION", version), ("RATTLE_COMMIT", "dev"))


class Folder:
    """What a build leaves for its user in rattle/build/incremental/NAME: the compiler, the library and build.sh, as in a release.

    NAME is a link to a folder of this run alone, so a second build at the same time changes nothing under a running program."""

    def __init__(self, rattle, name):
        self.base, self.name = Path(rattle, "build/incremental"), name
        self.base.mkdir(parents=True, exist_ok=True)
        self.path = Path(tempfile.mkdtemp(prefix=f"{name}.", dir=self.base))
        self.path.chmod(0o755)
        self.lock = Lock(self.path / "lock")
        self.lock.share()

    def add(self, file, name):
        place = self.path / name
        place.parent.mkdir(exist_ok=True)
        try:
            os.link(file.path, place)
        except OSError:  # The store is on another disk.
            shutil.copyfile(file.path, place)
            place.chmod(0o555)

    def fill(self, build):
        self.add(build.compiler_file(), "rattle")
        shutil.copy(build.rattle / "bootstrap/release/build.sh", self.path / "build.sh")
        if build.std:
            contracts = []
            for crate in build.std.crates.order:
                name = name_of(crate)
                for steps, roles in ((build.std.fronts, ("interface", "layouts")), (build.std.bodies, ("bodies", "exports")), (build.std.objects, ("object",))):
                    for role in roles:
                        if crate in steps:
                            self.add(steps[crate].results[role], f"std/{name}.{ {'interface': 'rti', 'layouts': 'rtc', 'bodies': 'rtb', 'exports': 'rtg', 'object': 'rto'}[role] }")
                (self.path / f"std/{name}.rts").symlink_to(f"{name}.rto")
                if crate in build.std.contract_lists:
                    text = Path(build.std.contract_lists[crate].results["contracts"].path).read_text(encoding="utf-8")
                    # As make-std.sh does: only the contracts of the traits' methods go into contracts.jsonl.
                    contracts += [line for line in text.splitlines() if '"owner":{"kind":"trait"' in line]
            if contracts:
                (self.path / "std/contracts.jsonl").write_text("".join(line + "\n" for line in contracts), encoding="utf-8")

    def publish(self):
        """Point NAME at this folder, and remove those of earlier runs that have ended."""
        link = self.base / self.name
        draft = self.path / "link"
        draft.symlink_to(self.path.name)
        os.replace(draft, link)
        for other in self.base.glob(f"{self.name}.*"):
            if other != self.path and other.is_dir():
                try:
                    lock = Lock(other / "lock")
                except OSError:
                    continue
                if lock.take(wait=False):
                    shutil.rmtree(other, ignore_errors=True)
                lock.close()
        return link

    def close(self):
        self.lock.close()


def crate_name(path):
    """The name that build.sh gives a program."""
    name = re.sub(r"[^a-zA-Z0-9_]", "_", Path(path).stem)
    if re.match(r"[0-9]", name) or name in ("crate", "self", "Self", "super", "extern"):
        return "_" + name
    return "app" if name == "_" else name


def compile_program(folder, source, without_prover, variables_for):
    """Compile a program of one file with the new compiler. Returns its path, or None if the compiler refused it."""
    output = folder.path / "program"
    if not without_prover:
        words = [["bash", str(folder.path / "build.sh"), str(source), str(output)]]
    else:
        # That compiler has no `build`.
        name, library = crate_name(source), ["--library-crates", "core,os,access,heap,global,alloc,std"]
        std, made = folder.path / "std", folder.path / "program.rto"
        given = [word for it in ("core", "std") for word in ("--interface", str(std / f"{it}.rti"), "--codegen-interface", str(std / f"{it}.rtc"))]
        words = [[str(folder.path / "rattle"), "object", *library, "--crate-name", name, "--checks", name, "--lossy-casts", name,
                  "--output", str(made), *given, "--baseline", str(source)],
                 [str(folder.path / "rattle"), "link", "--unproved", *library, "--crate-name", name, "--output", str(output),
                  *map(str, sorted(std.glob("*.rto"))), str(made)]]
    for command in words:
        if subprocess.run(command, env=variables_for, stdin=subprocess.DEVNULL, check=False).returncode:
            return None
    output.chmod(0o755)
    return output


def run_with(folder, options):
    """Run what the command line asks for. Returns its exit status, or None if it asks for nothing."""
    variables_for = {**os.environ, "RATTLE": str(folder.path / "rattle"), "RATTLE_STD": str(folder.path / "std")}
    if options.run:
        program = compile_program(folder, os.path.abspath(options.run), options.without_prover, variables_for)
        if not program:
            return 1
        return subprocess.run([str(program)], env=variables_for, check=False).returncode
    if options.command:
        try:
            return subprocess.run(options.command, env=variables_for, check=False).returncode
        except OSError as error:
            say(f"cannot run {options.command[0]}: {error}")
            return 2
    return None


def summary(build, runner, seconds, folder, fit, build_key, source_key):
    """What was made and what was taken from before, and what the result is."""
    made = {}
    for step, _ in runner.ran:
        made.setdefault(step.kind, []).append(step.crate)
    total = len(runner.ran) + runner.kept
    lines = [f"given compiler: {build.given.describe()} (sha256 {build.given.file.sha[:16]})"]
    if fit["fits"]:
        lines.append("fit: the compiler's sources match the given compiler's")
    elif fit["changed"] is None:
        lines.append("fit: cannot tell whether the given compiler fits these sources; building the compiler from it")
    else:
        lines.append(f"fit: the given compiler does NOT fit these sources: {len(fit['changed'])} compiler file(s) differ, such as {fit['changed'][0]}; building the compiler from it")
    if build.image:
        lines.append("AnTT's image: " + ("built now" if "image" in made else "reused from earlier builds")
                     + f" (key {build.image.key()[:16]})")
    compiled = sorted({name_of(crate) for kind in ("interface", "bodies", "object") for crate in made.get(kind, [])})
    lines.append(f"built {len(runner.ran)} of {total} steps in {seconds:.1f} s"
                 + (f": crates {', '.join(compiled)}" if 0 < len(compiled) <= 12 else f": {len(compiled)} crates" if compiled else ": nothing to build"))
    kinds = _count_kinds(runner.reused)
    lines.append(f"reused {len(runner.reused)} steps from earlier builds"
                 + (": " + ", ".join(f"{k} {n}" for k, n in kinds.items()) if kinds else ""))
    lines.append(f"compiler: {folder}/rattle (sha256 {sha256_of(Path(folder, 'rattle'))[:16] if Path(folder, 'rattle').is_file() else 'given'}; "
                 f"sources {source_key}; key {build_key})")
    lines.append(f"result: {folder}/ ({'without the prover' if build.without_prover else build.level}); manifest: {folder}/result.json")
    lines.append("This is one step from the given compiler: no fixed point, and no proof. Before a release, run rattle/bootstrap.sh.")
    return lines


def check_fit(root, given, options):
    """Whether the given compiler's sources match the checkout's compiler sources, and which files differ."""
    changes = compilers.compiler_changes(root, given)
    return {"changed": changes, "fits": changes == []}


def once(root, store, options):
    start = time.monotonic()
    given = compilers.find(root, store, say, options.compiler, options.offline)
    wants_std = bool(options.run or options.command or options.with_std)
    fit = check_fit(root, given, options)
    runner = Runner(store, options.jobs)
    try:
        build = Build(root, store, given, options.level, options.without_prover, wants_std)
        build.root = Path(root)
        runner.run(build.steps)
    except Failed:
        say(f"given compiler: {given.describe()}")
        say("If an error is in a file that you didn't change, the given compiler doesn't fit these sources: name another with --compiler, "
            "or build one with rattle/bootstrap.sh.")
        raise
    seconds = time.monotonic() - start
    source_key, build_key = build.source_key(), build.build_key()
    folder = Folder(build.rattle, "without-prover" if options.without_prover else options.level)
    try:
        folder.fill(build)
        link = folder.publish()
        data = manifest(build, runner, options, given, link, seconds, fit)
        draft = folder.path / "result.json.draft"
        draft.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(draft, folder.path / "result.json")
        for line in summary(build, runner, seconds, link, fit, build_key, source_key):
            say(line)
        if options.json:
            print(json.dumps(data, indent=2))
        status = run_with(folder, options)
    finally:
        folder.close()
    return status or 0


def publish_session(rattle, folder):
    """Point rattle/build/incremental/session at this session's folder."""
    base = Path(rattle, "build/incremental")
    base.mkdir(parents=True, exist_ok=True)
    link = base / "session"
    draft = folder / "link"
    draft.symlink_to(folder.name)
    os.replace(draft, link)
    return link


def prepare_live_sources(root, store, given, jobs):
    """Writes the three generated source crates where a live `build --incremental` reads them."""
    build = Build(root, store, given, "dev", True, False)
    prerequisites = [step for step in build.steps if step.kind in ("antt", "generate", "source-hash")]
    Runner(store, jobs).run(prerequisites)
    generate = next(step for step in prerequisites if step.kind == "generate")
    source_hash = next(step for step in prerequisites if step.kind == "source-hash")
    rattle = Path(root, "rattle")
    for result, target in (
        (generate.results["listings"], rattle / "build/compiler/backend/abi/tables/listings/src/lib.rt"),
        (generate.results["logic-hashes"], rattle / "build/compiler/proving/logic-hashes/src/lib.rt"),
        (source_hash.results["source"], rattle / "build/compiler/cli/source-hash/src/lib.rt"),
    ):
        target.parent.mkdir(parents=True, exist_ok=True)
        draft = target.with_name(target.name + ".quick-draft")
        shutil.copyfile(result.path, draft)
        os.replace(draft, target)


def session_tree_key(rattle, target_app, run_file):
    """A content key of the files a live session reads."""
    reader = Reader()
    crates = Crates(rattle, STD if target_app else RATTLE)
    found = {}
    for crate in crates.order:
        if crate in GENERATED:
            continue
        folder = os.path.dirname(crates.root(crate))
        sources = Sources(reader).add_folder(Path(rattle, folder), folder)
        for name, digest in sources.parts():
            if digest is not None:
                found[name] = digest
    for extra in ("build/compiler/backend/abi/tables/listings/src/lib.rt", "build/compiler/proving/logic-hashes/src/lib.rt",
                  "build/compiler/cli/source-hash/src/lib.rt"):
        path = Path(rattle, extra)
        if path.is_file():
            found[extra] = sha256_of(path)
    if target_app and run_file:
        path = Path(run_file)
        if path.is_file():
            found[str(path)] = sha256_of(path)
    return key_of(["quick-session-sources-1", sorted(found.items())])


def fill_session_std(folder, rattle, store, compiler_path, jobs):
    """Builds the standard library at baseline level with the session compiler, into folder/std."""
    reader = Reader()
    crates = Crates(rattle, STD)
    sources = {}
    for crate in crates.order:
        inner = os.path.dirname(crates.root(crate))
        sources[crate] = Sources(reader).add_folder(Path(rattle, inner), inner)
    compiler = File(str(compiler_path), sha256_of(compiler_path))
    plan = Plan(crates, sources, compiler, "baseline", {}, (), own_std=True)
    runner = Runner(store, jobs)
    runner.run(plan.steps)
    std = Path(folder, "std")
    std.mkdir(parents=True, exist_ok=True)
    for crate in crates.order:
        name = name_of(crate)
        for made, roles in ((plan.fronts, {"interface": "rti", "layouts": "rtc"}), (plan.objects, {"object": "rto"})):
            for role, ending in roles.items():
                source = made[crate].results[role].path
                target = std / f"{name}.{ending}"
                target.unlink(missing_ok=True)
                try:
                    os.link(source, target)
                except OSError:
                    shutil.copyfile(source, target)
                    target.chmod(0o444)
        link = std / f"{name}.rts"
        link.unlink(missing_ok=True)
        link.symlink_to(f"{name}.rto")
    return std


def write_session_manifest(root, folder, link, given, fit, target, output, target_app, run_file, seconds, builds, last_build):
    source_key = session_tree_key(Path(root, "rattle"), target_app, run_file)
    data = {
        "schema": 1,
        "session": True,
        "note": "Live session of `rattle build --unproved --incremental`: one step from the given compiler, no fixed point, and no proof.",
        "target": target,
        "without_prover": True,
        "compiler": {"path": str(link / output.name), "sha256": sha256_of(output) if output.is_file() else None},
        "sources": {"key": source_key,
                    "git_commit": (git_text(root, "rev-parse", "HEAD") or "").strip() or None,
                    "fits_given": fit["fits"], "changed_from_given": fit["changed"]},
        "key": key_of(["quick-session-1", target, source_key, given.file.sha]),
        "given": {"path": str(given.path), "sha256": given.file.sha, "place": given.place, "commit": given.commit,
                  "description": given.describe()},
        "built": {"builds": builds, "last_seconds": round(last_build, 3)},
        "result": str(link),
        "seconds": round(seconds, 2),
    }
    draft = folder / "result.json.draft"
    draft.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(draft, folder / "result.json")
    return data


def live_session(root, store, options):
    """Keeps one compiler process alive, rebuilding the no-prover compiler or the program at each Enter."""
    started = time.monotonic()
    root = Path(root)
    rattle = root / "rattle"
    given = compilers.find(root, store, say, options.compiler, options.offline)
    fit = check_fit(root, given, options)
    if fit["fits"]:
        say(f"given compiler fits these sources: {given.describe()}")
    elif fit["changed"] is None:
        say(f"given compiler: {given.describe()}; cannot tell whether it fits these sources")
    else:
        say(f"given compiler does NOT fit these sources: {len(fit['changed'])} compiler file(s) differ, such as {fit['changed'][0]}")
    target_app = bool(options.run and fit["fits"] and not options.command)
    target = "app" if target_app else "bootstrap"
    if not target_app:
        say("preparing generated sources for the live build")
        prepare_live_sources(root, store, given, options.jobs)
    base = rattle / "build/incremental"
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=f"session.{target}.", dir=base))
    folder.chmod(0o755)
    link = publish_session(rattle, folder)

    def start(target):
        """Starts the session compiler for a target, and says the file each build writes. The app target builds the
        library and the program with the given compiler; the bootstrap target builds the compiler itself from these
        sources, which is what a build of the compiler needs."""
        if target == "app":
            name, extra, made, crates = "app", [], folder / "program", Crates(rattle, STD)
        else:
            name, made, crates = "bootstrap", folder / "rattle", Crates(rattle, WITHOUT_PROVER)
            words = dict(variables())
            extra = ["--unchecked", "--env", f"cli/RATTLE_COMMIT={words['RATTLE_COMMIT']}", "--env", f"cli/RATTLE_VERSION={words['RATTLE_VERSION']}"]
        specs = []
        for crate in crates.order:
            root_path = (f"build/{folder_of(crate)}/src/lib.rt" if crate in GENERATED else crates.root(crate))
            specs.append(f"{name_of(crate)}={root_path}," + ",".join(name_of(dep) for dep in crates.dependencies[crate]))
        if target == "app":
            specs.append(f"app={os.path.abspath(options.run)},core,std")
        command = [str(given.file.path), "build", "--unproved", "--incremental", *extra, "--crate-name", name, "--output", str(made),
                   "--library-crates", LIBRARY, *specs]
        return subprocess.Popen(command, cwd=rattle, env=environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE), made

    def stop(proc):
        """Ends the session compiler and waits for it, so that no build is left running."""
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    say(f"starting the live build in {folder} (edit files, press Enter to rebuild, `q` to quit)")
    proc = None
    builds, last, failed = 0, 0.0, False
    try:
        proc, output = start(target)
        prompt = f"session {target}: press Enter to rebuild, `q` to quit> "
        while True:
            # The build runs and answers by itself, and only then waits for a line. The newline goes from the second
            # round on, so that every answer read here is the one of the build that was asked for.
            began = time.monotonic()
            answer = proc.stdout.readline()
            took = time.monotonic() - began
            said = answer.decode("utf-8", "replace").strip()
            if not answer:
                # The compiler ended without an answer: it crashed, or it is no build with --incremental. That is no
                # success, so the session ends with a failure rather than an empty exit status.
                failed = True
                ended = None
                try:
                    ended = proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                except OSError:
                    pass
                say(f"the compiler ended without an answer (exit status {ended}): it crashed, or it is no build with --incremental")
                break
            builds += 1
            last = took
            if target == "app":
                # The fit is judged again each round: a compiler edit means the build above was made by a compiler that
                # no longer matches these sources, and the app target never builds the compiler itself. The session
                # changes to the bootstrap target, so the compiler rebuilds itself and the program follows with it.
                now = check_fit(root, given, options)
                if not now["fits"]:
                    changed = now["changed"]
                    say(f"the compiler sources changed ({len(changed)} file(s), such as {changed[0]}): the program above "
                        f"was built by a compiler that no longer fits these sources; changing the session to the bootstrap target")
                    fit = now
                    target, target_app = "bootstrap", False
                    prompt = f"session {target}: press Enter to rebuild, `q` to quit> "
                    stop(proc)
                    try:
                        prepare_live_sources(root, store, given, options.jobs)
                    except (Failed, Changed) as error:
                        say(f"generated sources could not be refreshed: {error}")
                    proc, output = start(target)
                    continue
            failed = said != "ok"
            if failed:
                # The compiler answers `failed` and waits for the next line, as the README promises, so the session goes on.
                say(f"live build failed after {took:.2f} s: {said}")
            else:
                output.chmod(0o755)
                say(f"built {output.name} in {took:.2f} s (sha256 {sha256_of(output)[:16]})")
                if target_app:
                    if subprocess.run([str(output)], env={**environment(), "RATTLE": str(output)}, check=False).returncode:
                        say(f"program ended with a non-zero status")
                else:
                    view = type("SessionFolder", (), {"path": folder})()
                    if options.run:
                        # A library that does not build is no end to the session, as a failed build is not: say so and
                        # go on. Changed (a file saved while the library was being built) is caught here too, or it
                        # would end the session with a traceback.
                        try:
                            fill_session_std(folder, rattle, store, output, options.jobs)
                        except (Failed, Changed) as error:
                            say(f"the library did not build with the new compiler: {error}")
                        else:
                            variables_for = {**os.environ, "RATTLE": str(output), "RATTLE_STD": str(Path(folder, "std"))}
                            program = compile_program(view, os.path.abspath(options.run), True, variables_for)
                            if not program:
                                say("the program did not compile with the new compiler")
                            elif subprocess.run([str(program)], env=variables_for, check=False).returncode:
                                say("program ended with a non-zero status")
                    if options.command:
                        # The library is refreshed after every successful build, so an edit in rattle/library or in the
                        # compiler reaches the library the command gets; what did not change is reused by its key.
                        try:
                            fill_session_std(folder, rattle, store, output, options.jobs)
                        except (Failed, Changed) as error:
                            say(f"the library did not build with the new compiler: {error}")
                        if Path(folder, "std").is_dir():
                            variables_for = {**os.environ, "RATTLE": str(output), "RATTLE_STD": str(Path(folder, "std"))}
                            subprocess.run(options.command, env=variables_for, check=False)
            write_session_manifest(root, folder, link, given, fit, target, output, target_app, options.run,
                                   time.monotonic() - started, builds, last)
            say(f"compiler: {link}/{output.name}; sources {session_tree_key(rattle, target_app, options.run)}; "
                f"key {key_of(['quick-session-1', target, session_tree_key(rattle, target_app, options.run), given.file.sha])}")
            say("This is one step from the given compiler: no fixed point, and no proof. Before a release, run rattle/bootstrap.sh.")
            sys.stdout.write(prompt)
            sys.stdout.flush()
            line = sys.stdin.readline()
            if not line or line.strip() == "q":
                break
            if target == "bootstrap":
                # The generated sources are written again before each build, so an edit to the logic or to the
                # listings' tables reaches the build below, and the session's key shows it.
                try:
                    prepare_live_sources(root, store, given, options.jobs)
                except (Failed, Changed) as error:
                    say(f"generated sources could not be refreshed: {error}; the build below uses the ones already written")
            if proc.stdin is not None:
                proc.stdin.write(b"\n")
                proc.stdin.flush()
    finally:
        stop(proc)
    return 1 if failed else 0


def arguments(words):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", metavar="FILE.rt", help="compile this program with the result, and run it")
    parser.add_argument("--level", choices=LEVELS, default="dev", help="of the compiler that is built (default: dev)")
    parser.add_argument("--without-prover", action="store_true", help="the compiler with no prover, optimizer or AnTT, which has the whole front end")
    parser.add_argument("--session", action="store_true", help="--without-prover, and keep running")
    parser.add_argument("--compiler", metavar="FILE", help="the finished compiler to start from (default: one that is found or downloaded)")
    parser.add_argument("--with-std", action="store_true", help="build the library for the new compiler also if nothing is run")
    parser.add_argument("--offline", action="store_true", help="download no compiler")
    parser.add_argument("--jobs", type=int, metavar="N", default=len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1,
                        help="steps at once (default: one for each processor)")
    parser.add_argument("--store", type=Path, metavar="FOLDER", default=default_store(), help="where results are kept (default: %(default)s)")
    parser.add_argument("--disk-limit", type=float, metavar="GIB", default=DISK_LIMIT, help="what that folder may take (default: %(default)s)")
    parser.add_argument("--json", action="store_true", help="print the manifest of what was built as JSON")
    parser.add_argument("command", nargs="*", metavar="COMMAND", help="after `--`: what to run with the result")
    options = parser.parse_args(words)
    if options.run and options.command:
        parser.error("either --run or a command")
    if options.jobs < 1:
        parser.error("--jobs needs at least 1")
    if options.session:
        options.without_prover = True
    return options


def main(words):
    options = arguments(words)
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        say("this needs x86-64 Linux: that is what a finished compiler runs on")
        return 2
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        store = Store(options.store)
    except NotAStore as error:
        print(error, file=sys.stderr)
        return 2
    try:
        if options.session:
            return live_session(ROOT, store, options)
        for _ in range(ROUNDS):
            try:
                return once(ROOT, store, options)
            except Changed as error:
                say(f"{error} changed while it was being built; starting again")
        say("a source changes all the time, so nothing was built")
        return 1
    except compilers.NoCompiler as error:
        print(error, file=sys.stderr)
        return 2
    except Failed as error:
        print(error, file=sys.stderr)
        return 1
    except Changed as error:  # Only from the start of a session: every later round catches it itself.
        say(f"{error} changed while it was being built; start the session again")
        return 1
    finally:
        store.shrink(options.disk_limit * GIB)
        store.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
