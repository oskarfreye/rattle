# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The two things that the compiler needs AnTT for, and that Cargo builds: the image, which is AnTT as a library inside the
compiler, and the program `antt`, which prints the source of one crate.

They take minutes, so they are kept like every other result, under a hash of all that they are built from. On a miss Cargo runs in one
folder that all worktrees share. The sources are copied into it, and only a file whose content differs is written. So Cargo, which goes by
the times of files, sees each change and nothing else, whichever worktree or branch the build is for.
"""
import os
import shutil
import sys
from pathlib import Path

from crates import Failed, Step, run_steps_sh
from sources import Sources
from store import Lock, sha256_of

sys.path.append(str(Path(__file__).resolve().parents[1] / "ci"))
from compiler import is_input  # noqa: E402 (the rule for what a compiler is built from is written there once)

FILES = ("rattle/bootstrap/steps.sh", "rattle/bootstrap/for-musl.sh", "rattle/bazel/rust.bzl")
FOLDERS = ("rattle/bootstrap/image", "rattle/compiler/antt-facade")

# Cargo reads this one too, wherever it builds. It is no part of the copy.
CONFIGURATION = "cargo/config.toml"

# What `build_image` and `build_antt` in steps.sh make, from rattle/.
IMAGE = "build/cargo/x86_64-unknown-linux-musl/release/image"
PROGRAM = "build/cargo/release/antt"
# As bootstrap.sh does when it is given a compiler: `antt` then has little to do.
PROGRAM_OPTIONS = "--config profile.release.lto=false --config profile.release.codegen-units=16"


def antt_sources(root, reader):
    """All that Cargo may read. It is more than the image needs, and then Cargo has nothing to do."""
    sources = Sources(reader)
    sources.add_folder(Path(root, "antt"), "antt", lambda inner: is_input(f"antt/{inner}/file") and inner != "target")
    # Cargo reads the manifest of every workspace member, even a tool that is no input (antt/tools/...):
    # a member whose Cargo.toml is missing breaks the build before a crate is compiled. Its `src`
    # comes along too, since cargo finds a member's targets there and refuses one without them.
    for manifest in sorted(Path(root, "antt", "tools").glob("*/Cargo.toml")):
        sources.add_file(manifest, f"antt/tools/{manifest.parent.name}/Cargo.toml")
        if (manifest.parent / "src").is_dir():
            sources.add_folder(manifest.parent / "src", f"antt/tools/{manifest.parent.name}/src")
    # Cargo parses every member's manifest and checks the targets it declares, so the tests, examples
    # and benches that is_input leaves out of a crate come back here: a declared target whose file
    # is missing breaks the parse before a crate is compiled. A release build never compiles them.
    for base in (Path(root, "antt", "crates"), Path(root, "antt", "kernels")):
        for crate in sorted(base.glob("*")):
            for folder in ("tests", "examples", "benches"):
                if (crate / folder).is_dir():
                    sources.add_folder(crate / folder, f"antt/{crate.parent.name}/{crate.name}/{folder}")
    for folder in FOLDERS:
        sources.add_folder(Path(root, folder), folder)
    for file in FILES:
        sources.add_file(Path(root, file), file)
    home = os.environ.get("CARGO_HOME") or os.path.expanduser("~/.cargo")
    sources.add_file(Path(home, "config.toml"), CONFIGURATION)
    return sources


def copy_changed(sources, work):
    """Makes the copy in `work` hold these files and no others, and writes only those that differ."""

    def remove(place):
        """Removes what stands at a place: a file, a link, or a folder."""
        if place.is_symlink() or place.is_file():
            place.unlink(missing_ok=True)
        elif place.is_dir():
            shutil.rmtree(place, ignore_errors=True)

    for name, sha in sources.hashes.items():
        place = work / name
        if name == CONFIGURATION:
            continue
        if sha is None:
            remove(place)  # The source is gone: an old copy would be built from.
            continue
        if not (place.is_file() and sha256_of(place) == sha):
            # The place may hold what the layout no longer has: a folder where a file is, or a file where a folder
            # is. Either would break the copy, so whatever stands there goes.
            remove(place)
            parent = place.parent
            if parent.exists() and not parent.is_dir():
                remove(parent)
            parent.mkdir(parents=True, exist_ok=True)
            draft = place.with_name(place.name + ".draft")
            shutil.copyfile(sources.paths[name], draft)
            shutil.copymode(sources.paths[name], draft)
            os.replace(draft, place)
    for top in ("antt", "rattle"):
        for base, folders, names in os.walk(work / top):
            if Path(base) == work / "rattle":
                folders[:] = [it for it in folders if it != "build"]
            for name in names:
                path = Path(base, name)
                if path.relative_to(work).as_posix() not in sources.hashes:
                    path.unlink()


class CargoStep(Step):
    """Builds one of the two with Cargo, through the function of steps.sh that the bootstrap uses."""

    def __init__(self, kind, root, reader, folder, say, words=()):
        super().__init__(kind, "AnTT", "", list(words), [kind], antt_sources(root, reader))
        self.work, self.say = Path(folder), say

    def run(self, scratch):
        cargo = shutil.which("cargo") or shutil.which("cargo", path=os.path.expanduser("~/.cargo/bin"))
        if not cargo:
            raise Failed(f"AnTT's {self.kind} has to be built once, and that needs Rust, but there is no `cargo`: see https://rustup.rs. "
                         "Rustup then gets the version that antt/rust-toolchain.toml names.")
        self.work.mkdir(parents=True, exist_ok=True)
        lock = Lock(self.work / "lock")
        try:
            if not lock.take(wait=False):
                self.say(f"waiting for another build of AnTT in {self.work}")
                lock.take()
            copy_changed(self.sources, self.work)
            self.sources.check()
            return {self.kind: self.build(self.work / "rattle", {"PATH": os.path.dirname(cargo) + os.pathsep + os.environ["PATH"]}, scratch)}
        finally:
            lock.close()

    @staticmethod
    def taken(path, scratch):
        """A copy, since Cargo writes the next one to the same place."""
        place = scratch / f"{path.name}.{path.name}"
        shutil.copy(path, place)
        return place


class ProgramStep(CargoStep):
    def __init__(self, root, reader, folder, say):
        super().__init__("antt", root, reader, folder, say)

    def build(self, rattle, variables, scratch):
        self.say("building the program `antt`, once for these sources of AnTT (minutes)")
        run_steps_sh(rattle, f"build_antt antt {PROGRAM_OPTIONS}", "cannot build `antt`", variables)
        return self.taken(rattle / PROGRAM, scratch)


class ImageStep(CargoStep):
    """`shims` and `imports` are what the compiler wrote for the image: the functions that it calls, and their names."""

    def __init__(self, root, reader, folder, say, shims, imports):
        super().__init__("image", root, reader, folder, say, [shims, imports])
        self.shims, self.imports = shims, imports

    def build(self, rattle, variables, scratch):
        self.say("building AnTT's image, once for these sources of AnTT (10 minutes or more)")
        given = rattle / "build/stage2"  # where `build_image` looks for them
        given.mkdir(parents=True, exist_ok=True)
        for name, of in (("antt.shims", self.shims), ("rattle.imports", self.imports)):
            (given / name).unlink(missing_ok=True)
            shutil.copyfile(of.file().path, given / name)
        run_steps_sh(rattle, "build_image", "cannot build AnTT's image", variables)
        return self.taken(rattle / IMAGE, scratch)
