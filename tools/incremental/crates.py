# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The crates of a program, and the steps that build them with one given compiler.

These are the steps of `optimize` and `link` in rattle/bootstrap/steps.sh; compare.py runs both with a real compiler,
and fails when the bytes they make no longer agree. Two things differ, and neither changes a byte of the
program: one process writes both interfaces of a crate, and at the dev level an object is given what the crates below export instead
of all their bodies, as in rattle/bazel/rules.bzl. So an edit inside a function reaches fewer objects.
"""
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

from sources import Sources
from store import File, key_of

# Raise this when the same inputs have to give a new result, because this script does something else with them.
FORMAT = 1

LIBRARY = "core,os,access,heap,global,alloc,std"
RATTLE, WITHOUT_PROVER = "compiler/cli/rattle", "compiler/cli/bootstrap"
STD = "library/std"
PROFILE = "compiler/cli/rattle/profile.txt"
LEVELS = ("dev", "O3")

# The crates whose source is computed (`generate_sources` in steps.sh).
LISTINGS = "compiler/backend/abi/tables/listings:table_listings"
LOGIC_HASHES = "compiler/proving/logic-hashes:logic_hashes"
SOURCE_HASH = "compiler/cli/source-hash:compiler_source"
GENERATED = (LISTINGS, LOGIC_HASHES, SOURCE_HASH)

# The files that the steps write. The compiler refuses other endings for some of them.
ENDINGS = {"interface": "rti", "layouts": "rtc", "bodies": "rtb", "exports": "rtg", "object": "rto", "program": "link",
           "source": "rt", "shims": "shims", "imports": "imports", "image": "image", "antt": "antt", "contracts": "contracts"}

DEPENDENCY = re.compile(r'^ *(?:deps = \[)?"//([^"\n]*)', re.M)

# What the prover's threads and a user's shell would set, a build must not see.
KEPT_VARIABLES = ("PATH", "HOME", "TMPDIR", "CARGO_HOME", "RUSTUP_HOME")


class Failed(Exception):
    """A step ended badly. The text is what it printed."""


def environment():
    return {**{name: os.environ[name] for name in KEPT_VARIABLES if name in os.environ}, "LC_ALL": "C"}


def name_of(crate):
    return re.split("[/:]", crate)[-1]


def folder_of(crate):
    return crate.partition(":")[0]


class Crates:
    """A crate and all those below it, each after its dependencies, in the order of `crates` in steps.sh."""

    def __init__(self, rattle, top):
        self.rattle, self.top = Path(rattle), top
        self.dependencies = {}
        self.order = self._from(top)
        # Seen from another crate the same ones can have another order, and an object lists what it was given in that order.
        self.below = {crate: self._from(crate)[:-1] for crate in self.order}

    def _from(self, top):
        seen, order = set(), []

        def visit(crate):
            if crate not in seen:
                seen.add(crate)
                for dependency in self._named_by(crate):
                    visit(dependency)
                order.append(crate)

        visit(top)
        return order

    def _named_by(self, crate):
        if crate not in self.dependencies:
            path = self.rattle / folder_of(crate) / "BUILD.bazel"
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as error:
                raise Failed(f"cannot read the build file of {crate}: {error}") from error
            found = [] if crate == "library/core" else ["library/core"]
            self.dependencies[crate] = found + [it for it in DEPENDENCY.findall(text) if it not in found]
        return self.dependencies[crate]
    def root(self, crate):
        """The path of the crate's root module from rattle/."""
        for path in ("src/lib.rt", "src/main.rt"):
            if (self.rattle / folder_of(crate) / path).is_file():
                return f"{folder_of(crate)}/{path}"
        raise Failed(f"{crate} has no src/lib.rt and no src/main.rt")


class Out:
    """In a step's words: the file that it writes for this role."""

    def __init__(self, role):
        self.role = role


class Of:
    """In a step's words: what another step wrote for this role."""

    def __init__(self, step, role):
        self.step, self.role = step, role

    def file(self):
        return self.step.results[self.role]


class Source:
    """In a step's words: a file of the checkout. What it holds is among the step's sources."""

    def __init__(self, path):
        self.path = path


class Computed(Of):
    """In a step's words: a crate's root module that another step wrote. The step sees it at the path that steps.sh gives it, since the
    compiler writes that path into the bodies."""

    def __init__(self, step, role, crate):
        super().__init__(step, role)
        self.path = f"build/{folder_of(crate)}/src/lib.rt"


class Step:
    """One run of a compiler. `parts` is all that its result depends on, so the hash of that is its key."""

    def __init__(self, kind, crate, compiler, words, roles, sources=None, folder=None):
        self.kind, self.crate, self.name = kind, crate, f"{kind} {crate}"
        self.compiler, self.words, self.roles = compiler, words, roles
        self.sources, self.folder = sources, folder
        self.needs = [word.step for word in (compiler, *words) if isinstance(word, Of)]
        self.results = None

    def _part(self, word):
        if isinstance(word, Out):
            return ["out", word.role]
        if isinstance(word, Source):
            return ["source", word.path]
        if isinstance(word, Computed):
            return ["computed", word.path, word.file().sha]
        if isinstance(word, (Of, File)):
            return ["file", (word.file() if isinstance(word, Of) else word).sha]
        return ["word", word]

    def parts(self):
        return [FORMAT, self.kind, *(self._part(word) for word in (self.compiler, *self.words)), self.sources.parts() if self.sources else []]

    def key(self):
        return key_of(self.parts())

    def _path(self, word, outputs):
        if isinstance(word, Out):
            return str(outputs[word.role])
        if isinstance(word, Computed):
            return word.path
        if isinstance(word, Of):
            return word.file().path
        return word.path if isinstance(word, (Source, File)) else word

    def run(self, scratch):
        """Runs the step, and returns the paths of what it wrote by role."""
        outputs = {role: scratch / f"{name_of(self.crate)}.{ENDINGS[role]}" for role in self.roles}
        command = [self._path(word, outputs) for word in (self.compiler, *self.words)]
        folder = self.folder
        for word in self.words:
            if isinstance(word, Computed):
                folder = scratch  # The other paths of such a step are absolute.
                (scratch / word.path).parent.mkdir(parents=True)
                shutil.copyfile(word.file().path, scratch / word.path)
        done = subprocess.run(command, cwd=folder, env=environment(), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        if done.returncode:
            raise Failed(done.stdout.decode("utf-8", "replace").rstrip() or f"`{self.kind}` of {self.crate} ended with {done.returncode}")
        missing = [role for role, path in outputs.items() if not path.is_file()]
        if missing:
            raise Failed(f"`{self.kind}` of {self.crate} wrote no {missing[0]}")
        return outputs


class GenerateStep(Step):
    """Runs `generate_sources` of steps.sh for the two crates whose source AnTT and the logic give.

    It runs in a folder that looks like the checkout to the function but has a build/ of its own, so the checkout's stays as it is."""

    ROLES = {"listings": LISTINGS, "logic-hashes": LOGIC_HASHES}
    LINKS = ("antt", "x86-model", "rattle/antt", "rattle/bazel", "rattle/bootstrap", "rattle/compiler", "rattle/library", "rattle/logic")
    # What it reads, but for the crates' sources: it hashes those too, and that hash isn't taken (see SourceHashStep).
    FOLDERS = ("antt/lib", "antt/port", "x86-model", "rattle/bazel", "rattle/logic", "rattle/compiler/backend/abi/tables",
               "rattle/compiler/backend/abi/layout/usable", "rattle/compiler/proving/logic-hashes")
    FILES = ("rattle/bootstrap/steps.sh",)

    def __init__(self, root, reader, antt):
        sources = Sources(reader)
        for folder in self.FOLDERS:
            sources.add_folder(Path(root, folder), folder, lambda inner: not inner.endswith(".lake"))
        for file in self.FILES:
            sources.add_file(Path(root, file), file)
        super().__init__("generate", "the listings and the logic's hashes", "", [antt], list(self.ROLES), sources)
        self.root, self.antt = Path(root), antt

    def run(self, scratch):
        tree = scratch / "tree"
        for link in self.LINKS:
            (tree / link).parent.mkdir(parents=True, exist_ok=True)
            (tree / link).symlink_to(self.root / link)
        programs = tree / "rattle/build/cargo/release"  # steps.sh looks for `antt` here first.
        programs.mkdir(parents=True)
        (programs / "antt").symlink_to(self.antt.file().path)
        run_steps_sh(tree / "rattle", "generate_sources", f"cannot write the source of {self.crate}")
        return {role: tree / "rattle/build" / folder_of(crate) / "src/lib.rt" for role, crate in self.ROLES.items()}


def run_steps_sh(rattle, script, problem, variables=()):
    """Runs functions of bootstrap/steps.sh in this rattle/ folder."""
    done = subprocess.run(["bash", "-c", f"set -euo pipefail\nsource bootstrap/steps.sh\n{script}"], cwd=rattle,
                          env={**environment(), **dict(variables)}, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    if done.returncode:
        text = done.stdout.decode("utf-8", "replace").rstrip().splitlines()[-40:]
        raise Failed(f"{problem}:\n" + "\n".join(text))

class SourceHashStep(Step):
    """The crate with the hash of the compiler's sources, as `hash_compiler` in steps.sh and source-hash/quote.sh write it."""

    def __init__(self, crates, sources, listings, logic_hashes):
        super().__init__("source-hash", SOURCE_HASH, "", [it for it in (listings, logic_hashes) if it], ["source"])
        self.crates, self.of = crates, sources
        self.computed = [(crate, of) for crate, of in ((LISTINGS, listings), (LOGIC_HASHES, logic_hashes)) if of]

    def lines(self):
        """What `sha256sum` prints for each `.rt` file. A folder that two crates share counts twice, as it does there."""
        lines = [f"{of.file().sha}  {folder_of(crate)}/src/lib.rt" for crate, of in self.computed]
        for crate in self.crates.order:
            if crate in GENERATED:
                continue
            folder = os.path.dirname(self.crates.root(crate))
            sources = self.of[crate]
            for name, sha in sources.hashes.items():
                # `find` without -L doesn't go into a folder that is a link.
                if name.endswith(".rt") and not name.startswith(f"{folder}/..") and not self._below_a_link(folder, name):
                    lines.append(f"{sha}  {name}")
        return lines

    def _below_a_link(self, folder, name):
        parent = os.path.dirname(name)
        while len(parent) > len(folder):
            if (self.crates.rattle / parent).is_symlink():
                return True
            parent = os.path.dirname(parent)
        return False

    def text(self):
        listed = "".join(line + "\n" for line in sorted(self.lines(), key=str.encode))
        digest = hashlib.sha256(listed.encode()).hexdigest()[:16]
        return f'#![dialect(Rust)]\npub const HASH: &[u8] = b"{digest}";\n'

    def parts(self):
        return [FORMAT, self.kind, self.text()]

    def run(self, scratch):
        output = scratch / f"source.{ENDINGS['source']}"
        output.write_text(self.text(), encoding="utf-8", newline="\n")
        return {"source": output}


class Plan:
    """The steps for some crates with one compiler. `compiler` is a File, or what another step wrote. `contracts` adds
    the `contract-list` step of each crate, which only a compiler that has that step runs."""

    def __init__(self, crates, sources, compiler, level, generated, variables, own_std=False, contracts=False):
        self.crates, self.sources, self.compiler, self.level = crates, sources, compiler, level
        self.generated, self.variables, self.own_std = generated, variables, own_std
        self.contracts = contracts
        self.fronts, self.bodies, self.objects, self.contract_lists, self.steps = {}, {}, {}, {}, []
        for crate in crates.order:
            self._add_crate(crate)

    def step(self, kind, crate, words, roles, sources=None):
        words = [kind, "--library-crates", LIBRARY, "--crate-name", name_of(crate), "--output", Out(roles[0]), *words]
        step = Step(kind, crate, self.compiler, words, roles, sources, self.crates.rattle)
        self.steps.append(step)
        return step

    def source_words(self, crate):
        """What each step that reads source is given: variables for `env!`, the interfaces of the crates that it names, and its root."""
        words = []
        if name_of(crate) == "cli":
            for name, value in self.variables:
                words += ["--env", f"cli/{name}={value}"]
        for dependency in self.crates.dependencies[crate]:
            front = self.fronts[dependency]
            words += ["--interface", Of(front, "interface"), "--codegen-interface", Of(front, "layouts")]
        return [*words, self.generated[crate] if crate in GENERATED else Source(self.crates.root(crate))]

    def _add_crate(self, crate):
        words, sources = self.source_words(crate), self.sources.get(crate)
        front = self.step("interface", crate, ["--codegen-output", Out("layouts"), *words], ["interface", "layouts"], sources)
        self.fronts[crate] = front
        if self.level == "baseline":
            self.objects[crate] = self.step("object", crate, [*words[:-1], "--baseline", words[-1]], ["object"], sources)
            if self.contracts:
                self.contract_lists[crate] = self.step("contract-list", crate, words, ["contracts"], sources)
            return
        bodies = self.step("bodies", crate, ["--export-output", Out("exports"), *words], ["bodies", "exports"], sources)
        self.bodies[crate] = bodies
        level, role, sources = [], "exports", None
        if self.level == "O3":
            level, role = ["-O3"], "bodies"
            if self.own_std:  # As in rattle/bazel/rules.bzl: the standard library of a program has no profile.
                level += ["--threads", "8"]
            else:
                level += ["--profile", Source(PROFILE)]
                sources = self.sources[PROFILE]
        if self.own_std:
            # As make-std.sh does: every crate before this one is given to the object, not only its dependencies.
            below = self.crates.order[:self.crates.order.index(crate)]
        else:
            below = self.crates.below[crate]
        self.objects[crate] = self.step("object", crate, [*level, Of(bodies, "bodies"), *[Of(self.bodies[it], role) for it in below]],
                                        ["object"], sources)
        if self.contracts:
            self.contract_lists[crate] = self.step("contract-list", crate, words, ["contracts"], sources)

    def link(self, program, image=None):
        # In the order of steps.sh, which is that of the files' names.
        objects = sorted(self.crates.order, key=lambda crate: f"{name_of(crate)}.object".encode())
        words = ["--unproved", *(["--image", image] if image else []), *(Of(self.objects[it], "object") for it in objects)]
        return self.step("link", program, words, ["program"])
