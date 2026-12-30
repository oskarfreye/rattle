# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Unit tests of tools/incremental that need no compiler: the store, the reading of sources, the keys of a step, what
compare.py accepts as the same, and a live session against a stand-in compiler. They run on Windows too, except the
session and the ones that run a program: the build itself needs x86-64 Linux."""
import contextlib
import hashlib
import io
import os
import platform
import re
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import antt  # noqa: E402
import build  # noqa: E402
import compare  # noqa: E402
import crates  # noqa: E402
import given  # noqa: E402
from sources import Changed, Reader, Sources  # noqa: E402
from store import File, NotAStore, Store, key_of, sha256_of  # noqa: E402


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="store-"))
        self.addCleanup(self.clean)
        self.store = Store(self.folder)
        self.addCleanup(self.store.close)

    def clean(self):
        for base, _, names in os.walk(self.folder):
            for name in names:
                try:
                    os.chmod(os.path.join(base, name), stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass

    def test_a_kept_result_is_found_again_under_its_key(self):
        made = write(self.folder / "out.rto", "the object")
        expected = sha256_of(made)
        found = self.store.put("key1", {"object": made}, 1.5)
        self.assertEqual(found["object"].sha, expected)
        again = self.store.find("key1")
        self.assertIsNotNone(again)
        self.assertEqual(again["object"].sha, found["object"].sha)
        self.assertEqual(again["object"].path, found["object"].path)

    def test_a_result_that_was_changed_is_not_used(self):
        made = write(self.folder / "out.rto", "the object")
        self.store.put("key1", {"object": made})
        place = Path(self.store.find("key1")["object"].path)
        place.chmod(stat.S_IWRITE | stat.S_IREAD)
        place.write_text("changed", encoding="utf-8")
        self.assertIsNone(self.store.find("key1"))

    def test_a_kept_file_changed_with_its_size_and_time_restored_is_not_used(self):
        made = write(self.folder / "out.rto", "the object")
        self.store.put("key1", {"object": made})
        place = Path(self.store.find("key1")["object"].path)
        state = place.stat()
        place.chmod(stat.S_IWRITE | stat.S_IREAD)
        place.write_text("THE OBJECT", encoding="utf-8")  # the same length, so only the content says it changed
        os.utime(place, ns=(state.st_atime_ns, state.st_mtime_ns))
        self.assertIsNone(self.store.find("key1"))

    def test_a_broken_record_is_not_used(self):
        (self.store.results / "key1.json").write_text("{not json", encoding="utf-8")
        self.assertIsNone(self.store.find("key1"))

    def test_the_same_content_kept_twice_leaves_one_file_and_both_records(self):
        first = write(self.folder / "a.rto", "same")
        second = write(self.folder / "b.rto", "same")
        one = self.store.put("key1", {"object": first})
        two = self.store.put("key2", {"object": second})
        self.assertEqual(one["object"].path, two["object"].path)
        self.store.shrink(1 << 40)  # far under the limit, so nothing goes
        self.assertIsNotNone(self.store.find("key1"))
        self.assertIsNotNone(self.store.find("key2"))

    def test_shrink_removes_what_no_record_names_and_what_was_cut_off(self):
        made = write(self.folder / "out.rto", "kept")
        self.store.put("key1", {"object": made})
        orphan = self.store.files / ("0" * 64 + ".rto")
        orphan.write_bytes(b"nobody names me")
        left = self.store.scratch()
        (left / "half").write_text("cut off", encoding="utf-8")
        self.store.shrink(1 << 40)
        self.assertFalse(orphan.exists())
        self.assertEqual(list(self.store.tmp.iterdir()), [])
        self.assertIsNotNone(self.store.find("key1"))

    def test_shrink_removes_the_least_used_cheap_result_first(self):
        cheap = write(self.folder / "cheap.rto", "cheap")
        costly = write(self.folder / "costly.rto", "costly" * 20_000)
        self.store.put("cheap", {"object": cheap}, 1.0)
        self.store.put("costly", {"object": costly}, 120.0)
        # A limit between what is left after the cheap one and what is there now: the cheap one goes, the costly stays.
        before = self.store.size()
        room = os.path.getsize(self.store.results / "cheap.json") + os.path.getsize(Path(self.store.find("cheap")["object"].path))
        self.store.shrink(before - room + 1)
        self.assertIsNone(self.store.find("cheap"))
        self.assertIsNotNone(self.store.find("costly"))

    def test_a_key_sees_the_order_of_its_parts(self):
        self.assertNotEqual(key_of(["a", ["b"]]), key_of([["a"], "b"]))
        self.assertEqual(key_of(["a", 1]), key_of(["a", 1]))

    def test_a_folder_without_the_marker_is_not_a_store_and_is_left_alone(self):
        # `shrink` empties tmp/ and removes what no record names, so it must never run on a folder that is not the
        # tool's: a folder without the marker that is not empty is somebody else's, and is left as it is.
        foreign = self.folder / "foreign"
        (foreign / "tmp").mkdir(parents=True)
        (foreign / "tmp" / "important.txt").write_text("mine", encoding="utf-8")
        with self.assertRaises(NotAStore):
            Store(foreign)
        self.assertEqual((foreign / "tmp" / "important.txt").read_text(encoding="utf-8"), "mine")
        self.assertFalse((foreign / "results").exists())
        self.assertFalse((foreign / "rattle-incremental-store").exists())

    def test_a_new_or_empty_folder_becomes_a_store_and_carries_the_marker(self):
        fresh = self.folder / "fresh"
        made = Store(fresh)
        self.assertTrue((fresh / "rattle-incremental-store").is_file())
        made.close()
        again = Store(fresh)  # the marker is there: the folder is a store, and shrink may run on it
        self.addCleanup(again.close)
        self.assertTrue((fresh / "results").is_dir())


class SourcesTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="sources-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        self.reader = Reader()

    def test_a_file_is_read_once_however_often(self):
        path = write(self.folder / "a.rt", "pub fn f() {}")
        first = self.reader.read(path)
        self.reader.read(path)
        self.assertEqual(len(self.reader.known), 1)
        self.assertEqual(first[0], hashlib.sha256(b"pub fn f() {}").hexdigest())

    def test_a_file_that_is_not_there_has_no_hash(self):
        hash_, state, included = self.reader.read(self.folder / "missing.rt")
        self.assertIsNone(hash_)
        self.assertIsNone(state)
        self.assertEqual(included, ())

    def test_included_files_are_named(self):
        path = write(self.folder / "a.rt", 'const X: &str = include_str!("data.txt");\nconst Y: &[u8] = include_bytes!("b.bin");')
        _, _, included = self.reader.read(path)
        self.assertEqual(included, ("data.txt", "b.bin"))

    def test_a_folder_gives_every_file_under_its_name(self):
        write(self.folder / "crate/src/a.rt", "a")
        write(self.folder / "crate/src/sub/b.rt", "b")
        sources = Sources(self.reader).add_folder(self.folder / "crate", "crate")
        self.assertEqual(sorted(sources.hashes), ["crate/src/a.rt", "crate/src/sub/b.rt"])
        sources.check()

    def test_a_file_written_while_the_step_ran_is_a_change(self):
        path = write(self.folder / "crate/src/a.rt", "a")
        sources = Sources(self.reader).add_folder(self.folder / "crate", "crate")
        path.write_text("changed", encoding="utf-8")
        os.utime(path, ns=(path.stat().st_atime_ns + 10**9, path.stat().st_mtime_ns + 10**9))
        with self.assertRaises(Changed):
            sources.check()

    def test_a_file_added_or_removed_while_the_step_ran_is_a_change(self):
        write(self.folder / "crate/src/a.rt", "a")
        sources = Sources(self.reader).add_folder(self.folder / "crate", "crate")
        write(self.folder / "crate/src/b.rt", "b")
        with self.assertRaises(Changed):
            sources.check()
        sources2 = Sources(self.reader).add_folder(self.folder / "crate", "crate")
        (self.folder / "crate/src/b.rt").unlink()
        with self.assertRaises(Changed):
            sources2.check()

    def test_an_included_file_outside_the_folder_is_read_too(self):
        write(self.folder / "crate/src/a.rt", 'const X: &str = include_str!("../../data.txt");')
        write(self.folder / "data.txt", "data")
        sources = Sources(self.reader).add_folder(self.folder / "crate", "crate")
        self.assertIn("crate/../data.txt", sources.hashes)

    def test_a_link_to_a_folder_is_followed_but_not_in_circles(self):
        try:
            (self.folder / "real").mkdir()
            write(self.folder / "real/a.rt", "a")
            os.symlink(self.folder / "real", self.folder / "link")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks need rights on this machine")
        names = [name for name, _ in __import__("sources").files_below(self.folder)]
        self.assertIn("link/a.rt", names)
        self.assertIn("real/a.rt", names)


class CratesTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="crates-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        self.rattle = self.folder / "rattle"
        for crate, deps in (("library/core", ""), ("library/os", '\nrattle_library(name = "os", deps = [\n    "//library/core",\n])'),
                            ("library/std", '\nrattle_library(name = "std", deps = [\n    "//library/os",\n    "//library/core",\n])')):
            write(self.rattle / crate / "BUILD.bazel", f'rattle_library(name = "{crate.split("/")[-1]}"{deps}')
            write(self.rattle / crate / "src/lib.rt", f"// {crate}\n")

    def test_names_and_folders(self):
        self.assertEqual(crates.name_of("library/core"), "core")
        self.assertEqual(crates.name_of("compiler/cli/rattle:rattle"), "rattle")
        self.assertEqual(crates.folder_of("compiler/cli/rattle:rattle"), "compiler/cli/rattle")

    def test_a_crate_comes_after_what_it_needs(self):
        order = crates.Crates(self.rattle, "library/std").order
        self.assertEqual(order.index("library/core") < order.index("library/os") < order.index("library/std"), True)

    def test_every_crate_needs_core(self):
        self.assertEqual(crates.Crates(self.rattle, "library/os").dependencies["library/os"], ["library/core"])
        self.assertEqual(crates.Crates(self.rattle, "library/core").dependencies["library/core"], [])

    def test_a_step_key_follows_what_it_reads(self):
        reader = Reader()
        first = write(self.folder / "a.rt", "a")
        sources = Sources(reader).add_file(first, "a.rt")
        compiler = File(self.folder / "rattle", "0" * 64)
        one = crates.Step("interface", "library/core", compiler, [crates.Out("interface")], ["interface"], sources)
        two = crates.Step("interface", "library/core", compiler, [crates.Out("interface")], ["interface"], sources)
        self.assertEqual(one.key(), two.key())
        first.write_text("changed", encoding="utf-8")
        changed = Sources(Reader()).add_file(first, "a.rt")
        three = crates.Step("interface", "library/core", compiler, [crates.Out("interface")], ["interface"], changed)
        self.assertNotEqual(one.key(), three.key())

    def test_a_step_key_follows_the_compiler_and_its_words(self):
        compiler = File(self.folder / "rattle", "0" * 64)
        other = File(self.folder / "rattle", "1" * 64)
        words = [crates.Out("interface")]
        base = crates.Step("interface", "library/core", compiler, words, ["interface"])
        self.assertNotEqual(base.key(), crates.Step("interface", "library/core", other, words, ["interface"]).key())
        self.assertNotEqual(base.key(), crates.Step("bodies", "library/core", compiler, words, ["interface"]).key())
        self.assertNotEqual(base.key(), crates.Step("interface", "library/core", compiler, [crates.Out("bodies")], ["interface"]).key())

    def test_an_own_std_object_takes_every_earlier_crate_as_make_std_sh_does(self):
        # A graph where a crate in the middle has fewer dependencies than the crates before it: `global` needs only
        # `core`, but `os` and `access` come before it, as in the library of the checkout.
        for crate, deps in (("library/access", ["//library/os"]), ("library/global", []),
                            ("library/std", ["//library/access", "//library/global"])):
            listed = "".join(f'        "{dep}",\n' for dep in deps)
            write(self.rattle / crate / "BUILD.bazel", f'rattle_library(\n    name = "{crate.split("/")[-1]}",\n    deps = [\n{listed}    ],\n)\n')
            write(self.rattle / crate / "src/lib.rt", f"// {crate}\n")
        graph = crates.Crates(self.rattle, "library/std")
        self.assertEqual(graph.order, ["library/core", "library/os", "library/access", "library/global", "library/std"])
        reader = Reader()
        sources = {crate: Sources(reader).add_file(self.rattle / crate / "src/lib.rt", crate) for crate in graph.order}
        sources[crates.PROFILE] = Sources(reader).add_file(write(self.folder / "profile.txt", "profile"), crates.PROFILE)
        compiler = File(self.rattle / "rattle", "0" * 64)
        for own_std, expected in ((True, ["library/core", "library/os", "library/access"]), (False, ["library/core"])):
            plan = crates.Plan(graph, sources, compiler, "O3", {}, (), own_std=own_std, contracts=True)
            step = plan.objects["library/global"]
            took = [word.step.crate for word in step.words if isinstance(word, crates.Of) and word.step.crate != "library/global"]
            self.assertEqual(took, expected)
            self.assertEqual(sorted(plan.contract_lists), sorted(graph.order))  # the contract-list step of every crate, as make-std.sh runs it


class CompareTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="compare-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))

    def object(self, name, files, code=b"the code"):
        listed = b"\n".join(files)
        path = self.folder / name
        path.write_bytes(b"rattle 0123456789abcdef object\n" + struct.pack("<Q", len(listed)) + listed + code)
        return path

    def test_code_of_ignores_the_list_of_files(self):
        one = self.object("one.rto", [b"a.rt", b"b.rt"])
        two = self.object("two.rto", [b"a.rt", b"c.rt", b"d.rt"])
        self.assertEqual(compare.code_of(one), compare.code_of(two))

    def test_code_of_refuses_what_is_no_object(self):
        bad = self.folder / "bad.rto"
        bad.write_bytes(b"not an object\n")
        with self.assertRaises(crates.Failed):
            compare.code_of(bad)

    def test_at_dev_an_object_with_another_list_but_the_same_code_is_the_same(self):
        one = self.object("one.rto", [b"a.rt"], b"same code")
        two = self.object("two.rto", [b"a.rt", b"b.rt"], b"same code")
        self.assertTrue(compare.is_same("object of core", one, two, "dev"))
        self.assertFalse(compare.is_same("object of core", one, two, "O3"))
        self.assertFalse(compare.is_same("interface of core", one, two, "dev"))


class GivenTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="given-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))

    def test_a_compiler_from_below_is_measured_in_commits_of_its_sources(self):
        git = lambda *words: subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *words],  # noqa: E731
                                            cwd=self.folder, check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        write(self.folder / "rattle/compiler/base/src/a.rt", "a")
        git("add", ".")
        git("commit", "-qm", "first")
        old = git("rev-parse", "HEAD")
        write(self.folder / "rattle/library/core/src/b.rt", "b")
        git("add", ".")
        git("commit", "-qm", "second")
        judge = given.judge(self.folder, self.folder / "rattle", "test", old)
        self.assertTrue(judge.is_ancestor)
        self.assertEqual(judge.distance, 1)  # the second commit touched the library
        unknown = given.judge(self.folder, self.folder / "rattle", "test", "f" * 40)
        self.assertIsNone(unknown.distance)
        self.assertFalse(unknown.is_ancestor)

    def test_a_compiler_built_from_changed_sources_says_which_files_those_are(self):
        git = lambda *words: subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *words],  # noqa: E731
                                            cwd=self.folder, check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        write(self.folder / "rattle/compiler/base/src/a.rt", "a")
        git("add", ".")
        git("commit", "-qm", "first")
        old = git("rev-parse", "HEAD")
        write(self.folder / "rattle/compiler/base/src/a.rt", "changed")
        git("add", ".")
        git("commit", "-qm", "second")
        judge = given.judge(self.folder, self.folder / "rattle", "test", old)
        changes = given.compiler_changes(self.folder, judge)
        self.assertEqual(changes, ["rattle/compiler/base/src/a.rt"])

    def test_a_compiler_that_says_nothing_cannot_be_judged_and_says_so(self):
        # The seed that CI starts from is such a compiler: it has no `--version`, and the fit check cannot tell.
        silent = given.judge(self.folder, self.folder / "rattle", "test", None)
        self.assertIsNone(silent.distance)
        self.assertFalse(silent.is_ancestor)
        self.assertIsNone(given.compiler_changes(self.folder, silent))
        self.assertIn("says nothing", silent.describe())

    def test_the_fit_check_reads_the_rule_of_tools_ci_compiler_py(self):
        # A module of a crate under `specs/`, and a file under `third_party`, are compiler sources: the old pathspecs
        # left both out, so a change in either went unseen and the tool said the sources matched.
        git = lambda *words: subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *words],  # noqa: E731
                                            cwd=self.folder, check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        write(self.folder / "rattle/compiler/proving/statements/src/functions/specs/triples.rt", "a")
        write(self.folder / "rattle/third_party/closures/captures.rt", "a")
        write(self.folder / "antt/docs/guide.md", "a")  # no compiler input: left out
        git("add", ".")
        git("commit", "-qm", "first")
        old = git("rev-parse", "HEAD")
        write(self.folder / "rattle/compiler/proving/statements/src/functions/specs/triples.rt", "changed")
        write(self.folder / "rattle/third_party/closures/captures.rt", "changed")
        git("add", ".")
        git("commit", "-qm", "second")
        judge = given.judge(self.folder, self.folder / "rattle", "test", old)
        changes = given.compiler_changes(self.folder, judge)
        self.assertEqual(changes, ["rattle/compiler/proving/statements/src/functions/specs/triples.rt",
                                   "rattle/third_party/closures/captures.rt"])


def checkout(folder, graph, top):
    """A git repository with a rattle/ folder: each crate a BUILD.bazel that names its dependencies and a src/lib.rt."""
    root = Path(folder)
    for crate, deps in graph.items():
        listed = "".join(f'        "//{dep}",\n' for dep in deps)
        write(root / "rattle" / crate / "BUILD.bazel", f'rattle_library(\n    name = "{crates.name_of(crate)}",\n    deps = [\n{listed}    ],\n)\n')
        write(root / "rattle" / crate / "src/lib.rt", f"// {crate}\n")
    git = lambda *words: subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@x", *words],  # noqa: E731
                                        cwd=root, check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "first")
    return root, git("rev-parse", "HEAD")


class PrepareTest(unittest.TestCase):
    """prepare_live_sources, with the three prerequisite steps already kept: it must write the generated crates."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="prepare-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        root, commit = checkout(self.folder / "checkout", {
            "library/core": [],
            "compiler/driver": ["library/core"],
            "compiler/cli/rattle": ["compiler/driver"],
            "compiler/cli/bootstrap": ["compiler/driver"],
        }, "compiler/cli/rattle")
        self.root, self.commit = root, commit
        self.store = Store(self.folder / "store")
        self.addCleanup(self.store.close)
        self.given = given.judge(self.root, self.folder / "rattle", "test", self.commit)
        self.given.file = File(str(self.folder / "rattle"), "0" * 64)

    def test_it_writes_the_three_generated_crates_from_what_is_kept(self):
        tool = build.Build(self.root, self.store, self.given, "dev", True, False)
        steps = {step.kind: step for step in tool.steps if step.kind in ("antt", "generate", "source-hash")}
        antt, generate, source_hash = steps["antt"], steps["generate"], steps["source-hash"]
        antt_file = write(self.folder / "antt", "fake antt\n")
        antt.results = {"antt": File(str(antt_file), sha256_of(antt_file))}
        self.store.put(antt.key(), {"antt": antt_file})
        listings, logic = write(self.folder / "listings.rt", "// listings\n"), write(self.folder / "logic.rt", "// logic\n")
        generate.results = {"listings": File(str(listings), sha256_of(listings)), "logic-hashes": File(str(logic), sha256_of(logic))}
        self.store.put(generate.key(), {"listings": listings, "logic-hashes": logic})
        source = write(self.folder / "source.rt", "// source\n")
        self.store.put(source_hash.key(), {"source": source})
        build.prepare_live_sources(self.root, self.store, self.given, 1)
        rattle = self.root / "rattle"
        self.assertEqual((rattle / "build/compiler/backend/abi/tables/listings/src/lib.rt").read_text(encoding="utf-8"), "// listings\n")
        self.assertEqual((rattle / "build/compiler/proving/logic-hashes/src/lib.rt").read_text(encoding="utf-8"), "// logic\n")
        self.assertEqual((rattle / "build/compiler/cli/source-hash/src/lib.rt").read_text(encoding="utf-8"), "// source\n")


NEEDS_LINUX = unittest.skipIf(platform.system() != "Linux" or platform.machine() != "x86_64",
                              "it runs a compiler, as the build itself does, and that is x86-64 Linux")


@NEEDS_LINUX
class NamedCompilerTest(unittest.TestCase):
    """--compiler accepts a compiler that says nothing, as the text at the top of given.py says, and refuses no file."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="named-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        self.store = Store(self.folder / "store")
        self.addCleanup(self.store.close)

    def stand_in(self, text):
        path = self.folder / "rattle"
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_a_named_compiler_that_says_nothing_is_accepted(self):
        found = given.find(self.folder, self.store, build.say, str(self.stand_in("#!/bin/sh\nexit 0\n")))
        self.assertIsNone(found.commit)
        self.assertIsNone(found.distance)
        self.assertIsNotNone(found.file)
        self.assertTrue(Path(found.file.path).is_file())

    def test_a_named_file_that_is_no_compiler_is_refused(self):
        missing = self.folder / "no-such-file"
        with self.assertRaises(given.NoCompiler):
            given.find(self.folder, self.store, build.say, str(missing))
        not_a_compiler = self.folder / "notes.txt"
        not_a_compiler.write_text("no compiler here", encoding="utf-8")
        with self.assertRaises(given.NoCompiler):
            given.find(self.folder, self.store, build.say, str(not_a_compiler))

    def test_a_missing_compiler_ends_with_status_2(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = build.main(["--compiler", str(self.folder / "no-such-file"), "--offline",
                                 "--store", str(self.folder / "store2")])
        self.assertEqual(status, 2)
        self.assertIn("is no file", err.getvalue())


STAND_IN = r'''#!/usr/bin/env python3
# The compiler stand-in of the session tests: it plays the part of `build --incremental` as
# rattle/compiler/cli/rattle/src/build/incremental.rt writes it. `--version` says the checkout's commit; `build`
# writes what the build makes (PROGRAM, with this build's round in it), answers `ok` or `failed`, and waits for a
# line. FAIL_ON names the round that answers `failed` and writes nothing; CRASH_ON the round that ends without an
# answer; EDIT is a file the first build writes, as an edit of the compiler's sources would be.
import os
import sys

COMMIT = "__COMMIT__"
LOG = r"__LOG__"
RUNS = r"__RUNS__"
FAIL_ON = __FAIL_ON__
CRASH_ON = __CRASH_ON__
EDIT = r"__EDIT__"

PROGRAM = r"""__PROGRAM__"""


def wait_for_line():
    # As the real compiler does: it waits for a line, and ends when its input ends.
    while True:
        byte = sys.stdin.buffer.read(1)
        if not byte:
            sys.exit(0)
        if byte == b"\n":
            return


args = sys.argv[1:]
if "--version" in args:
    print(f"rattle 0.0-test (commit {COMMIT}, target x86_64-unknown-linux-gnu)")
    sys.exit(0)
output = args[args.index("--output") + 1]
crate = args[args.index("--crate-name") + 1] if "--crate-name" in args else "unknown"
if EDIT and not os.path.exists(EDIT):
    os.makedirs(os.path.dirname(EDIT), exist_ok=True)
    with open(EDIT, "w") as edited:
        edited.write("// an edit of the compiler's sources, made during the session\n")
round_ = 0
while True:
    round_ += 1
    if round_ == CRASH_ON:
        sys.exit(7)  # ends without an answer, as a crash or a build without --incremental does
    failed = round_ == FAIL_ON
    if not failed:
        with open(output, "w") as made:
            made.write(PROGRAM.replace("@@BUILD@@", str(round_)).replace("@@RUNS@@", RUNS))
        os.chmod(output, 0o755)
    with open(LOG, "a") as log:
        log.write(f"build {round_} {crate}" + (" failed" if failed else "") + "\n")
    sys.stdout.write("failed\n" if failed else "ok\n")
    sys.stdout.flush()
    wait_for_line()
'''

PROGRAM = r'''#!/usr/bin/env python3
# What a session build makes: a compiler of its round. Run with no argument it is the program of an app session and
# says `ran`; run with the words of a step it writes what the step asks for, saying its round, so that a library
# built with it shows the round too.
import os
import sys

BUILD = @@BUILD@@
RUNS = r"@@RUNS@@"

args = sys.argv[1:]
if not args:  # the program of an app session
    open(RUNS, "a").write("ran\n")
    sys.exit(0)


def emit(path, text):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w") as target:
        target.write(text)


if args[0] == "link":  # the program this compiler made: running it says `program`
    made = args[args.index("--output") + 1]
    emit(made, "#!/bin/sh\n" "echo program >> " + RUNS + "\n" "exit 0\n")
    os.chmod(made, 0o755)
elif "--output" in args:  # a library crate: interface, object or bodies
    emit(args[args.index("--output") + 1], "built " + str(BUILD) + "\n")
for flag in ("--codegen-output", "--export-output"):
    if flag in args:
        emit(args[args.index(flag) + 1], "layouts " + str(BUILD) + "\n")
sys.exit(0)
'''


@NEEDS_LINUX
class SessionTest(unittest.TestCase):
    """A live session against a stand-in compiler: the answers of the builds, going on after a failure, the fit
    judged again at each round, the generated sources written again before each build, and the library refreshed for
    the command.

    The stand-in plays the part of `build --incremental` as rattle/compiler/cli/rattle/src/build/incremental.rt
    writes it: it builds and answers by itself, and only then waits for a line. The session must read the first answer
    before it sends anything, and must go on when a build fails."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="session-"))
        self.addCleanup(self.clean)
        chain = ["core", "os", "access", "heap", "global", "alloc", "std"]
        crates = {"library/core": []}
        crates.update({f"library/{name}": [f"library/{chain[i - 1]}"] for i, name in enumerate(chain[1:], start=1)})
        # The compiler crates a bootstrap session builds and the session's key reads.
        crates["compiler/driver"] = ["library/core"]
        crates["compiler/cli/rattle"] = ["compiler/driver"]
        crates["compiler/cli/bootstrap"] = ["compiler/driver"]
        self.root, self.commit = checkout(self.folder / "checkout", crates, "library/std")
        self.store = Store(self.folder / "store")
        self.addCleanup(self.store.close)
        self.log = self.folder / "builds.log"
        self.ran = self.folder / "ran.log"
        self.stdlog = self.folder / "std.log"

    def clean(self):
        for base, _, names in os.walk(self.folder):
            for name in names:
                try:
                    os.chmod(os.path.join(base, name), stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
        __import__("shutil").rmtree(self.folder, ignore_errors=True)

    def stand_in(self, fail_on=0, crash_on=0, edit=None):
        """The compiler stand-in: see STAND_IN above; `edit` names a file the first build writes."""
        path = self.folder / "rattle-stand-in"
        path.write_text((STAND_IN
                         .replace("__COMMIT__", self.commit)
                         .replace("__LOG__", str(self.log))
                         .replace("__RUNS__", str(self.ran))
                         .replace("__FAIL_ON__", str(fail_on))
                         .replace("__CRASH_ON__", str(crash_on))
                         .replace("__EDIT__", edit or "")
                         .replace("__PROGRAM__", PROGRAM)), encoding="utf-8")
        path.chmod(0o755)
        return path

    def generated(self):
        """prepare_live_sources for the tests: it writes the three generated crates, each time with what the call
        count says, as an edit of the logic or of the listings' tables would change them. The real one needs a whole
        checkout, with AnTT and the tables; it returns the function and the list of its calls."""
        rattle = Path(self.root, "rattle")
        targets = (rattle / "build/compiler/backend/abi/tables/listings/src/lib.rt",
                   rattle / "build/compiler/proving/logic-hashes/src/lib.rt",
                   rattle / "build/compiler/cli/source-hash/src/lib.rt")
        calls = []

        def prepare(root, store, given, jobs):
            calls.append(len(calls) + 1)
            for path in targets:
                write(path, f"// generated {len(calls)}\n")

        return prepare, calls

    def session_words(self, stand_in, *extra):
        return ["--session", "--compiler", str(stand_in), "--store", str(self.folder / "store"), "--jobs", "1", *extra]

    def run_session(self, words, keys, prepare=None):
        """Runs a session against `words`, with `keys` as the lines the user types. The generated sources are
        written by `prepare` — the test's own, or one that stands in for it."""
        options = build.arguments(words)
        old_prepare, build.prepare_live_sources = build.prepare_live_sources, prepare or self.generated()[0]
        old_stdin, sys.stdin = sys.stdin, io.StringIO("".join(key + "\n" for key in keys))
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                status = build.live_session(self.root, self.store, options)
        finally:
            sys.stdin = old_stdin
            build.prepare_live_sources = old_prepare
        return status, out.getvalue(), err.getvalue()

    def test_each_enter_builds_once_and_the_session_goes_on_after_a_failure(self):
        # The second build fails, as the compiler answers `failed` and waits for the next line: the session must go on.
        # Three Enters and a `q` are three builds after the first, which the compiler runs by itself.
        hello = write(self.root / "hello.rt", "// hello\n")
        status, _, err = self.run_session(self.session_words(self.stand_in(fail_on=2), "--run", str(hello)), ["", "", "q"])
        self.assertEqual(status, 0)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(), ["build 1 app", "build 2 app failed", "build 3 app"])
        self.assertEqual(self.ran.read_text(encoding="utf-8").splitlines(), ["ran", "ran"])  # the program ran after both builds
        self.assertIn("live build failed", err)

    def test_the_session_ends_with_the_status_of_the_last_build(self):
        # Quitting after a failed build ends the session with 1, as the README says of a failed build.
        hello = write(self.root / "hello.rt", "// hello\n")
        status, _, _ = self.run_session(self.session_words(self.stand_in(fail_on=2), "--run", str(hello)), ["", "q"])
        self.assertEqual(status, 1)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(), ["build 1 app", "build 2 app failed"])
        self.assertEqual(self.ran.read_text(encoding="utf-8").splitlines(), ["ran"])

    def test_a_session_that_never_fails_keeps_building_at_each_enter(self):
        hello = write(self.root / "hello.rt", "// hello\n")
        status, _, _ = self.run_session(self.session_words(self.stand_in(), "--run", str(hello)), ["", "", "", "q"])
        self.assertEqual(status, 0)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(),
                         ["build 1 app", "build 2 app", "build 3 app", "build 4 app"])

    def test_a_compiler_edit_changes_the_session_to_the_bootstrap_target(self):
        # The fit is judged again each round. The stand-in writes an edit of a compiler source at its first build, as
        # a user would: the program above was built by a compiler that no longer fits these sources, so the session
        # changes to the bootstrap target, the compiler rebuilds itself, and the program is built with it and run.
        hello = write(self.root / "hello.rt", "// hello\n")
        stand_in = self.stand_in(edit=str(Path(self.root, "rattle/compiler/session-edit.rt")))
        status, _, err = self.run_session(self.session_words(stand_in, "--run", str(hello)), ["q"])
        self.assertEqual(status, 0)
        self.assertIn("changing the session to the bootstrap target", err)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(), ["build 1 app", "build 1 bootstrap"])
        self.assertEqual(self.ran.read_text(encoding="utf-8").splitlines(), ["program"])

    def test_generated_sources_are_written_again_before_each_build(self):
        # An edit to the logic or to the listings' tables must reach the build below: the generated sources are
        # written again before each build, and the session's key shows what they held.
        prepare, calls = self.generated()
        status, _, err = self.run_session(self.session_words(self.stand_in()), ["", "q"], prepare)
        self.assertEqual(status, 0)
        self.assertEqual(calls, [1, 2])  # once at the start, once before the build of the second round
        keys = re.findall(r"; sources ([0-9a-f]+);", err)
        self.assertEqual(len(keys), 2)
        self.assertNotEqual(keys[0], keys[1])
        self.assertEqual(Path(self.root, "rattle/build/compiler/backend/abi/tables/listings/src/lib.rt").read_text(encoding="utf-8"),
                         "// generated 2\n")

    def test_the_command_gets_the_library_refreshed_after_each_build(self):
        # `--session -- COMMAND` keeps the first library no more: after every successful build the library is
        # refreshed with the new compiler, so the command sees what the new compiler makes.
        words = self.session_words(self.stand_in(), "--", "sh", "-c", f'cat "$RATTLE_STD/std.rto" >> {self.stdlog}')
        status, _, _ = self.run_session(words, ["", "q"])
        self.assertEqual(status, 0)
        self.assertEqual(self.stdlog.read_text(encoding="utf-8").splitlines(), ["built 1", "built 2"])

    def test_a_compiler_that_ends_without_an_answer_ends_the_session_with_a_failure(self):
        # A compiler that crashes, or that has no --incremental, ends without an answer: that is no success.
        hello = write(self.root / "hello.rt", "// hello\n")
        status, _, err = self.run_session(self.session_words(self.stand_in(crash_on=1), "--run", str(hello)), ["q"])
        self.assertEqual(status, 1)
        self.assertIn("ended without an answer", err)
        self.assertIn("exit status 7", err)

    def test_a_session_builds_the_compiler_when_nothing_is_run(self):
        # A session with no --run and no command builds the compiler itself (the bootstrap target) from the given
        # compiler, at each build.
        status, _, err = self.run_session(self.session_words(self.stand_in()), ["", "q"])
        self.assertEqual(status, 0)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines(), ["build 1 bootstrap", "build 2 bootstrap"])
        self.assertIn("built rattle", err)


class ArgumentsTest(unittest.TestCase):
    def test_the_command_line(self):
        options = build.arguments(["--level", "O3", "--run", "a.rt"])
        self.assertEqual(options.level, "O3")
        self.assertEqual(options.run, "a.rt")
        self.assertEqual(build.arguments([]).level, "dev")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                build.arguments(["--run", "a.rt", "--", "echo"])
            with self.assertRaises(SystemExit):
                build.arguments(["--jobs", "0"])

    def test_a_session_is_without_prover(self):
        self.assertTrue(build.arguments(["--session"]).without_prover)


@NEEDS_LINUX
class FolderTest(unittest.TestCase):
    """Folder.fill, with a standard library: the files of a release go into the folder, and only the contracts of
    the traits' methods into contracts.jsonl, as make-std.sh does."""

    def test_fill_writes_the_std_files_and_the_contracts_of_the_traits(self):
        folder = Path(tempfile.mkdtemp(prefix="folder-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        root, _ = checkout(folder / "checkout", {"library/core": [], "library/std": ["library/core"]}, "library/std")
        rattle = root / "rattle"
        write(rattle / "bootstrap/release/build.sh", "#!/bin/sh\n")
        std = crates.Crates(rattle, crates.STD)
        fronts, bodies, objects, lists = {}, {}, {}, {}
        for crate in std.order:
            name = crates.name_of(crate)
            step = lambda results: type("Step", (), {"results": results})()  # noqa: E731
            for made, roles, endings in ((fronts, ("interface", "layouts"), ("rti", "rtc")),
                                         (bodies, ("bodies", "exports"), ("rtb", "rtg")),
                                         (objects, ("object",), ("rto",))):
                results = {}
                for role, ending in zip(roles, endings):
                    file = write(folder / f"{name}.{ending}", f"{role} of {name}")
                    results[role] = File(str(file), sha256_of(file))
                made[crate] = step(results)
            contracts = write(folder / f"{name}.contracts",
                              f'{{"owner":{{"kind":"trait"}},"name":"m-{name}"}}\n{{"owner":{{"kind":"struct"}},"name":"s-{name}"}}\n')
            lists[crate] = step({"contracts": File(str(contracts), sha256_of(contracts))})
        compiler = write(folder / "compiler", "the compiler")
        # A Plan of the shape fill reads: `contracts` the flag it has, `contract_lists` the steps of the crates.
        std_plan = type("Std", (), {"crates": std, "fronts": fronts, "bodies": bodies, "objects": objects,
                                    "contract_lists": lists, "contracts": True})()
        fake = type("Build", (), {"rattle": rattle, "std": std_plan,
                                  "compiler_file": lambda self: File(str(compiler), sha256_of(compiler))})()
        made = build.Folder(rattle, "dev")
        self.addCleanup(made.close)
        made.fill(fake)
        for crate in std.order:
            name = crates.name_of(crate)
            for ending in ("rti", "rtc", "rtb", "rtg", "rto"):
                self.assertTrue((made.path / "std" / f"{name}.{ending}").is_file(), f"{name}.{ending}")
            self.assertTrue((made.path / "std" / f"{name}.rts").is_symlink())
        self.assertEqual((made.path / "std/contracts.jsonl").read_text(encoding="utf-8"),
                         '{"owner":{"kind":"trait"},"name":"m-core"}\n{"owner":{"kind":"trait"},"name":"m-std"}\n')
        self.assertTrue((made.path / "rattle").is_file())
        self.assertTrue((made.path / "build.sh").is_file())


class AnttTest(unittest.TestCase):
    """copy_changed makes the work tree hold what the sources hold: a copy of a source that is gone goes, and a
    place where the layout changed type is reconciled before the copy."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="antt-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        self.reader = Reader()

    def test_a_copy_of_a_source_that_is_gone_is_removed(self):
        sources = Sources(self.reader)
        real = write(self.folder / "src/a.rt", "a")
        sources.add_file(real, "antt/a.rt")
        sources.add_file(self.folder / "gone.rt", "antt/gone.rt")  # no such file: its hash is None
        work = self.folder / "work"
        (work / "antt").mkdir(parents=True)
        write(work / "antt/a.rt", "a")
        write(work / "antt/gone.rt", "an old copy")
        antt.copy_changed(sources, work)
        self.assertEqual((work / "antt/a.rt").read_text(encoding="utf-8"), "a")
        self.assertFalse((work / "antt/gone.rt").exists())

    def test_a_file_where_the_layout_now_has_a_folder_is_removed(self):
        sources = Sources(self.reader)
        real = write(self.folder / "src/b.rt", "b")
        sources.add_file(real, "antt/b/c.rt")  # the layout has the folder antt/b now
        work = self.folder / "work"
        (work / "antt").mkdir(parents=True)
        write(work / "antt/b", "an old file")  # a file stands where the folder is
        antt.copy_changed(sources, work)
        self.assertTrue((work / "antt/b/c.rt").is_file())
        self.assertEqual((work / "antt/b/c.rt").read_text(encoding="utf-8"), "b")

    def test_a_folder_where_the_layout_now_has_a_file_is_removed(self):
        sources = Sources(self.reader)
        real = write(self.folder / "src/d.rt", "d")
        sources.add_file(real, "antt/d")  # the layout has the file antt/d now
        work = self.folder / "work"
        (work / "antt").mkdir(parents=True)
        (work / "antt/d").mkdir()
        write(work / "antt/d/old.rt", "old")
        antt.copy_changed(sources, work)
        self.assertTrue((work / "antt/d").is_file())
        self.assertEqual((work / "antt/d").read_text(encoding="utf-8"), "d")


if __name__ == "__main__":
    unittest.main()
