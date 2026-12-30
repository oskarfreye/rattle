# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""`build_image` of rattle/bootstrap/steps.sh can keep an image made from exactly these bytes under a key of
all that it is made of, and runs no Cargo when the next build finds it. A kept image that was out of date or
damaged would go into the compiler, and no later stage would notice, so the switch RATTLE_IMAGE_CACHE that
turns the cache on is off by default, the kept file is checked against the sha256 beside it, and one line
says when an image was kept. So a stand-in for Cargo writes down what it was given and what the sources
hold, and each case compares that with the files as they are, the count of the runs, and the cache.

The development image has a mark, a folder and a profile of its own, and bootstrap.sh never asks for it."""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

RATTLE = Path(__file__).resolve().parents[2] / "rattle"
BOOTSTRAP = RATTLE / "bootstrap"
MUSL = "x86_64-unknown-linux-musl"
IMAGE = f"build/cargo/{MUSL}/release/image"
DEV_IMAGE = f"build/cargo/{MUSL}/dev-image/image"
CACHE = "build/cargo/image-cache"
MARK = "AnTT's development image"
SWITCH = {"RATTLE_IMAGE_CACHE": "1"}

# It writes the image of the sources it knows of, and a line for every run it is given. Like the real Cargo it is
# given the flags and the wrapper, and none of the caller's variables (env -i takes them, and STRAY says so).
CARGO = f"""#!{sys.executable}
import hashlib, os, pathlib, sys
arguments = sys.argv[1:]
after = lambda name: arguments[arguments.index(name) + 1]
workspace = pathlib.Path(after("--manifest-path")).parent
profile = after("--profile") if "--profile" in arguments else "release"
out = pathlib.Path(after("--target-dir"), after("--target"), profile)
out.mkdir(parents=True, exist_ok=True)
if os.environ.get("RUSTFLAGS") is None or "STRAY" in os.environ:
    sys.exit("the caller's variables")
sources = [workspace / it for it in ("main.rs", "allocator.rs", "memory.rs", "antt.shims")]
(out / "image").write_text(" ".join(hashlib.sha256(it.read_bytes()).hexdigest() for it in sources))
# Like the real Cargo, the stand-in rewrites the workspace's lock file: the facade is a package antt's
# lock file lacks, and Cargo adds it. The key must not name the copy, or no image is ever kept.
lock = workspace / "Cargo.lock"
lock.write_text(lock.read_text() + '[[package]]\\nname = "antt-facade"\\n')
# The record of the runs lives beside the workspace, which build_image removes at the start of every build.
runs = workspace.parent / profile
runs.mkdir(parents=True, exist_ok=True)
with open(runs / "links", "a") as links:
    print(*arguments, file=links)
"""

# The Rust that image_key asks for its version, in antt/ the way Cargo runs it; it answers by the folder it
# is asked in, from a file the test turns, and nothing else.
RUSTC = '#!/bin/sh\ncase "$(pwd)" in\n  */antt) cat "%s" ;;\n  *) cat "%s" ;;\nesac\n'


def functions(script):
    return ["bash", "-euo", "pipefail", "-c", "source bootstrap/steps.sh\n" + script]


@unittest.skipUnless(sys.platform == "linux" and shutil.which("bash"), "needs bash and the tools of Linux")
class Image(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="image-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.rattle = self.root / "rattle"
        for name in ("bootstrap/steps.sh", "bootstrap/for-musl.sh", "bootstrap/image/Cargo.toml", "bootstrap/image/main.rs", "bazel/rust.bzl"):
            (self.rattle / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(RATTLE / name, self.rattle / name)
        for name in ("allocator.rs", "memory.rs"):
            self.write("bootstrap/image/" + name, "// " + name)
        self.write("build/stage2/antt.shims", "shims")
        self.write("build/stage2/rattle.imports", "imports")
        self.write("../antt/Cargo.lock", 'source = "a"\n')
        self.write("compiler/antt-facade/src/lib.rs", "// facade\n")
        self.tools = self.root / "tools"
        self.tool("cargo", CARGO)
        self.rustc_versions = {}
        for folder in ("antt", "rattle"):
            self.rustc_versions[folder] = self.root / f"rustc-version-{folder}"
            self.rustc_versions[folder].write_text("rustc 1.0.0\n")
        self.tool("rustc", RUSTC % (self.rustc_versions["antt"], self.rustc_versions["rattle"]))

    def write(self, name, text):
        path = self.rattle / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def tool(self, name, text):
        self.tools.mkdir(exist_ok=True)
        (self.tools / name).write_text(text, encoding="utf-8")
        (self.tools / name).chmod(0o755)

    def build(self, script="build_image", **env):
        base = {**os.environ, "PATH": f"{self.tools}:{os.environ['PATH']}", "STRAY": "1",
                "GIT_CEILING_DIRECTORIES": str(self.root.parent)}
        base.update(env)
        return subprocess.run(functions(script), cwd=self.rattle, env=base, capture_output=True, text=True)

    def links(self, profile="release"):
        path = self.rattle / "build" / "stage2" / profile / "links"
        return path.read_text().splitlines() if path.exists() else []

    def runs(self, profile="release"):
        return len(self.links(profile))

    def is_right(self):
        """Whether the installed image is what the sources now hold."""
        names = [f"bootstrap/image/{it}.rs" for it in ("main", "allocator", "memory")] + ["build/stage2/antt.shims"]
        sums = [hashlib.sha256((self.rattle / it).read_bytes()).hexdigest() for it in names]
        image = self.rattle / IMAGE
        return image.exists() and image.read_text() == " ".join(sums)

    def built(self, *arguments, **env):
        done = self.build(" ".join(["build_image", *arguments]), **env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done

    def cached(self):
        folder = self.rattle / CACHE
        return list(folder.glob("*.image")) if folder.exists() else []

    def test_the_cache_is_off_by_default(self):
        self.built("release")
        self.built("release")
        self.assertEqual(self.runs(), 2)
        self.assertFalse((self.rattle / CACHE).exists())
        self.assertTrue(self.is_right())

    def test_the_switch_off_builds_fresh_even_when_a_cache_stands(self):
        self.built("release", **SWITCH)
        self.built("release")
        self.assertEqual(self.runs(), 2)
        self.assertTrue(self.is_right())

    def test_the_same_files_link_once(self):
        self.built("release", **SWITCH)
        self.built("release", **SWITCH)
        # Writing the very bytes again changes no content, so the kept image is still the right one.
        for path in [*(self.rattle / "bootstrap").rglob("*"), *(self.rattle / "build/stage2").iterdir()]:
            if path.is_file():
                path.write_bytes(path.read_bytes())
        self.built("release", **SWITCH)
        self.assertEqual(self.runs(), 1)
        self.assertTrue(self.is_right())

    def test_each_changed_file_links_again(self):
        self.built("release", **SWITCH)
        changes = {"build/stage2/antt.shims": "// changed\n", "build/stage2/rattle.imports": "// changed\n",
                   "bootstrap/for-musl.sh": "# changed\n", "bootstrap/image/main.rs": "// changed\n",
                   "bootstrap/image/allocator.rs": "// changed\n", "bootstrap/image/memory.rs": "// changed\n",
                   "bazel/rust.bzl": "# changed\n", "bootstrap/steps.sh": "# changed\n", "../antt/Cargo.lock": "# changed\n"}
        for name, extra in changes.items():
            with self.subTest(name=name):
                self.write(name, (self.rattle / name).read_text(encoding="utf-8") + extra)
                before = self.runs()
                self.built("release", **SWITCH)
                self.assertEqual(self.runs(), before + 1)
                self.assertTrue(self.is_right())

    def test_the_environment_is_in_the_key(self):
        self.built("release", **SWITCH)
        self.built("release", **SWITCH, CARGO_HOME=str(self.root / "cargo-home"))
        self.assertEqual(self.runs(), 2)
        self.assertTrue(self.is_right())

    def test_the_rust_version_is_in_the_key(self):
        self.built("release", **SWITCH)
        # The version is asked in antt/, the folder Cargo runs in, with the environment Cargo gets.
        self.rustc_versions["antt"].write_text("rustc 2.0.0\n")
        self.built("release", **SWITCH)
        self.assertEqual(self.runs(), 2)
        # A version of another folder is not asked: turning it keeps the key, and the kept image stands.
        self.rustc_versions["antt"].write_text("rustc 1.0.0\n")
        self.rustc_versions["rattle"].write_text("rustc 9.0.0\n")
        self.built("release", **SWITCH)
        self.assertEqual(self.runs(), 2)
        self.assertTrue(self.is_right())

    def test_a_key_that_cannot_be_computed_caches_nothing(self):
        # A rustc that fails leaves image_key no key: the run takes no kept image and caches none, and says so.
        self.tool("rustc", f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
        done = self.build("build_image release", **SWITCH)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("key could not be computed", done.stderr)
        self.assertEqual(self.cached(), [])
        self.assertTrue(self.is_right())

    def test_the_cargo_config_is_in_the_key(self):
        cargo_home = self.root / "cargo-home"
        self.built("release", CARGO_HOME=str(cargo_home), **SWITCH)
        # A config Cargo reads can change the profile or patch a crate, so the one that is there is in the key.
        cargo_home.mkdir(parents=True, exist_ok=True)
        (cargo_home / "config.toml").write_text('[build]\nrustflags = ["-C", "overflow-checks=off"]\n')
        self.built("release", CARGO_HOME=str(cargo_home), **SWITCH)
        self.assertEqual(self.runs(), 2)
        self.assertTrue(self.is_right())

    def test_a_cargo_config_in_the_folder_is_in_the_key(self):
        self.built("release", **SWITCH)
        # Cargo reads .cargo/config.toml in antt/ and every folder above it; the walk over the sources
        # already covers antt/ itself, so a config above antt/ is what tests the walk up the folders.
        config_dir = self.root / ".cargo"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "config.toml").write_text("[build]\n")
        self.built("release", **SWITCH)
        self.assertEqual(self.runs(), 2)
        self.assertTrue(self.is_right())

    def test_the_old_config_name_is_in_the_key(self):
        cargo_home = self.root / "cargo-home"
        self.built("release", CARGO_HOME=str(cargo_home), **SWITCH)
        # Cargo reads the older name config beside config.toml, in $CARGO_HOME and in the .cargo folders;
        # one that is there is in the key.
        cargo_home.mkdir(parents=True, exist_ok=True)
        (cargo_home / "config").write_text("[build]\n")
        self.built("release", CARGO_HOME=str(cargo_home), **SWITCH)
        self.assertEqual(self.runs(), 2)
        self.assertTrue(self.is_right())

    def test_a_cargo_config_with_an_include_is_no_key(self):
        # A config that includes another file is not followed here, and a key with a gap in it is no key:
        # the run takes no kept image and caches none, and the image is still made. TOML can spell the
        # key `include =`, `[[include]]`, `[include]` or `"include" =`, so any line outside a comment
        # with the word `include` in it is no key, on the safe side.
        for text in ('include = "other.toml"\n[build]\n',
                     '[[include]]\npath = "other.toml"\n[build]\n',
                     '[include]\npath = "other.toml"\n[build]\n',
                     '"include" = "other.toml"\n[build]\n',
                     'build = { include = "other.toml" }\n'):
            with self.subTest(text=text):
                cargo_home = self.root / "cargo-home"
                cargo_home.mkdir(parents=True, exist_ok=True)
                (cargo_home / "config.toml").write_text(text)
                done = self.build("build_image release", CARGO_HOME=str(cargo_home), **SWITCH)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("key could not be computed", done.stderr)
                self.assertEqual(self.cached(), [])
                self.assertTrue(self.is_right())

    def test_a_commented_include_is_still_a_key(self):
        # The word `include` in a comment is not the key: the config is hashed, and the next build
        # finds the image this one kept.
        cargo_home = self.root / "cargo-home"
        cargo_home.mkdir(parents=True, exist_ok=True)
        (cargo_home / "config.toml").write_text('# include = "other.toml"\n[build]\n')
        self.built("release", CARGO_HOME=str(cargo_home), **SWITCH)
        self.built("release", CARGO_HOME=str(cargo_home), **SWITCH)
        self.assertEqual(self.runs(), 1)
        self.assertTrue(self.is_right())

    def test_a_missing_key_input_is_no_key(self):
        # The three scripts are hashed by name; one that is not there fails the key, and the run takes no
        # kept image and caches none.
        (self.rattle / "bootstrap" / "for-musl.sh").unlink()
        done = self.build("build_image release", **SWITCH)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("key could not be computed", done.stderr)
        self.assertEqual(self.cached(), [])
        self.assertTrue(self.is_right())

    def test_a_find_that_fails_leaves_no_key(self):
        # The walk over the sources fails: the key is no key, the run takes no kept image and caches none.
        self.tool("find", f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
        done = self.build("build_image release", **SWITCH)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("key could not be computed", done.stderr)
        self.assertEqual(self.cached(), [])
        self.assertTrue(self.is_right())

    def test_an_edit_during_the_build_is_not_kept(self):
        # The workspace links the live folders, so a source that changes while Cargo runs means the image is
        # not the one the key names; none is kept under it.
        facade = self.root / "rattle" / "compiler" / "antt-facade" / "src" / "lib.rs"
        self.tool("cargo", f'''#!{sys.executable}
import pathlib, sys
arguments = sys.argv[1:]
after = lambda name: arguments[arguments.index(name) + 1]
workspace = pathlib.Path(after("--manifest-path")).parent
profile = after("--profile")
out = pathlib.Path(after("--target-dir"), after("--target"), profile)
out.mkdir(parents=True, exist_ok=True)
(out / "image").write_text("the image of the build")
pathlib.Path({str(facade)!r}).write_text("// changed while the build ran\\n")
''')
        done = self.build("build_image release", **SWITCH)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.cached(), [])
        self.assertIn("sources changed during the build", done.stderr)

    def test_a_stopped_build_caches_nothing(self):
        self.tool("cargo", f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
        self.assertNotEqual(self.build("build_image release", **SWITCH).returncode, 0)
        self.assertEqual(self.cached(), [])
        self.assertFalse((self.rattle / IMAGE).exists())
        self.tool("cargo", CARGO)
        self.built("release", **SWITCH)
        self.assertEqual(len(self.cached()), 1)
        self.assertTrue(self.is_right())

    def test_a_kept_image_is_what_a_fresh_build_makes(self):
        self.built("release", **SWITCH)
        fresh = (self.rattle / IMAGE).read_bytes()
        (self.rattle / IMAGE).unlink()
        # The next build finds the kept image and runs no Cargo; what it installs is the fresh build's.
        done = self.built("release", **SWITCH)
        self.assertEqual(self.runs(), 1)
        self.assertIn("kept under", done.stdout)
        self.assertEqual((self.rattle / IMAGE).read_bytes(), fresh)

    def test_a_damaged_kept_image_is_rebuilt(self):
        self.built("release", **SWITCH)
        for kept in self.cached():
            kept.write_bytes(kept.read_bytes() + b"damaged")
        done = self.built("release", **SWITCH)
        self.assertEqual(self.runs(), 2)
        self.assertTrue(self.is_right())
        self.assertNotIn("kept under", done.stdout)

    def test_the_kept_line_says_the_key(self):
        self.built("release", **SWITCH)
        done = self.built("release", **SWITCH)
        self.assertEqual(self.runs(), 1)
        self.assertRegex(done.stdout, r"image: kept under [0-9a-f]{64}")
        self.assertEqual(len(re.findall("kept under", done.stdout)), 1)

    def test_the_cache_holds_only_the_newest_few(self):
        for count in range(6):
            self.write("bootstrap/image/main.rs", f"// {count}\n")
            self.built("release", **SWITCH)
        self.assertLessEqual(len(self.cached()), 4)
        self.assertTrue(self.is_right())

    def test_a_link_in_place_of_the_compilers_file_is_refused(self):
        self.built("release", **SWITCH)
        shims = self.rattle / "build" / "stage2" / "antt.shims"
        shims.rename(shims.with_name("elsewhere"))
        shims.symlink_to("elsewhere")
        done = self.build("build_image release", **SWITCH)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("not a plain file", done.stderr)

    def test_the_two_profiles_are_kept_under_different_keys(self):
        self.built("release", **SWITCH)
        self.built("dev-image", **SWITCH)
        self.assertEqual(self.runs("release"), 1)
        self.assertEqual(self.runs("dev-image"), 1)
        self.assertEqual(len(self.cached()), 2)
        self.assertTrue((self.rattle / IMAGE).exists())
        self.assertTrue((self.rattle / DEV_IMAGE).exists())

    def test_without_an_argument_it_is_the_image_of_a_release(self):
        self.built()
        self.assertEqual(self.runs(), 1)
        self.assertTrue((self.rattle / IMAGE).exists())
        self.assertFalse((self.rattle / DEV_IMAGE).exists())
        line = self.links("release")[0]
        self.assertIn("--profile release", line)
        self.assertNotIn("--cfg dev_image", line)

    def test_the_development_image_is_marked_and_has_a_place_of_its_own(self):
        self.built("release")
        release = (self.rattle / IMAGE).read_bytes()
        self.built("dev-image")
        self.assertTrue((self.rattle / DEV_IMAGE).exists())
        self.assertEqual((self.rattle / IMAGE).read_bytes(), release)
        line = self.links("dev-image")[0]
        self.assertIn("--profile dev-image", line)
        self.assertTrue(line.endswith(" --cfg dev_image"))
        self.assertNotEqual(self.build("build_image nonsense").returncode, 0)


@unittest.skipUnless(sys.platform == "linux" and shutil.which("bash"), "needs bash and the tools of Linux")
class Trace(unittest.TestCase):
    """The trace beside build/rattle, run with a stand-in that stops the build at stage 0: a run that
    stops early leaves the build/rattle of the run before, and the trace must be there for it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="trace-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.rattle = self.root / "rattle"
        for name in ("bootstrap.sh", "bootstrap/steps.sh", "bazel/rust.bzl"):
            (self.rattle / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(RATTLE / name, self.rattle / name)
        (self.root / "antt").mkdir()
        (self.root / "antt" / "Cargo.lock").write_text('source = "a"\n')
        self.tools = self.root / "tools"
        self.tools.mkdir()
        # Cargo that fails: the build stops at stage 0, below every stage that could install a compiler.
        (self.tools / "cargo").write_text(f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
        (self.tools / "cargo").chmod(0o755)

    def run_bootstrap(self, *arguments, **env):
        base = {**os.environ, "PATH": f"{self.tools}:{os.environ['PATH']}",
                "GIT_CEILING_DIRECTORIES": str(self.root.parent)}
        base.update(env)
        return subprocess.run(["bash", "bootstrap.sh", *arguments], cwd=self.rattle,
                              env=base, capture_output=True, text=True)

    def test_a_run_with_the_switch_leaves_the_trace_from_the_start(self):
        done = self.run_bootstrap(**SWITCH)
        self.assertNotEqual(done.returncode, 0)
        self.assertTrue((self.rattle / "build" / "rattle.kept-image").exists())

    def test_a_run_that_stops_early_keeps_a_trace_for_the_compiler_it_leaves(self):
        # A run with the switch, then a run without it that stops at stage 0: the build/rattle of the
        # first run is still there, and the trace must still be there for release.sh to refuse it.
        (self.rattle / "build").mkdir()
        (self.rattle / "build" / "rattle").write_text("#!/bin/sh\nexit 1\n")
        (self.rattle / "build" / "rattle.kept-image").write_text("")
        done = self.run_bootstrap("build/rattle")
        self.assertNotEqual(done.returncode, 0)
        self.assertTrue((self.rattle / "build" / "rattle").exists())
        self.assertTrue((self.rattle / "build" / "rattle.kept-image").exists())


class Settings(unittest.TestCase):
    def test_the_two_profiles(self):
        profiles = tomllib.loads((BOOTSTRAP / "image/Cargo.toml").read_text(encoding="utf-8"))["profile"]
        self.assertEqual(profiles["release"], {"lto": "fat", "codegen-units": 1, "trim-paths": "all", "overflow-checks": True,
                                               "package": {"antt-appendvec": {"debug-assertions": True}}})
        self.assertEqual(profiles["dev-image"]["inherits"], "release")
        self.assertEqual(set(profiles["dev-image"]) - {"inherits", "lto", "codegen-units", "incremental"}, set())

    def test_the_mark_is_in_no_other_image_and_release_sh_looks_for_it(self):
        main = (BOOTSTRAP / "image/main.rs").read_text(encoding="utf-8")
        self.assertRegex(main, r"#\[cfg\(dev_image\)\]\n#\[used\]\n#\[unsafe\(no_mangle\)\]\nstatic MARK: \[u8; %d\] = \*b\"%s\";" % (len(MARK), MARK))
        self.assertEqual(main.count(MARK), 1)
        self.assertIn(f'grep -qF "{MARK}" "$compiler"', (BOOTSTRAP / "release.sh").read_text(encoding="utf-8"))

    def test_the_bootstrap_takes_the_image_of_a_release_alone(self):
        text = (RATTLE / "bootstrap.sh").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"build_image.*", text), ["build_image"])
        self.assertEqual(set(re.findall(r"--image (\S+)", text)), {"$image"})
        self.assertNotRegex(text, r"dev.image|\bimage=")

    def test_bootstrap_leaves_a_trace_when_the_switch_is_on(self):
        text = (RATTLE / "bootstrap.sh").read_text(encoding="utf-8")
        # The trace is left from the start of a run with the switch, and removed only after the new
        # compiler is installed at the end of a run without it: a run that stops below the last stage
        # leaves the build/rattle of the run before, which may carry a kept image, and the trace must
        # still be there for it. release.sh refuses a compiler while the trace is there, whatever the
        # later shell's environment says.
        self.assertRegex(text, r'if \[ -n "\$\{RATTLE_IMAGE_CACHE:-\}" \]; then\n\s+: > build/rattle\.kept-image\nfi')
        self.assertRegex(text, r'if \[ -z "\$\{RATTLE_IMAGE_CACHE:-\}" \]; then\n\s+rm -f build/rattle\.kept-image\nfi')
        self.assertLess(text.index(": > build/rattle.kept-image"), text.index('echo "Stage 0"'))
        self.assertGreater(text.index("rm -f build/rattle.kept-image"), text.index("install build/stage5/rattle build/rattle"))


if __name__ == "__main__":
    unittest.main()