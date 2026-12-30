# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Which test programs passed before, for `par_tests.py run --passed FOLDER`. It is for work on AnTT: no gate reads it.

A program that passed is not started again while its key is the same. The key is a hash of what its result can hang on:

- the program itself, its arguments and the folder that it runs in, and each program of AnTT's that cargo built with it, such as `antt`;
- every file of AnTT's folder, by name and content. Left out are cargo's target folders and Python's __pycache__. A .rs file is
  compiled into the programs, so it counts by itself only for a program that may read it as a text: `may_read` tells.
  A path that goes up with `..`, bare or in a join, is keyed by what lies in the folders it reaches beside AnTT's. A path
  named in a way the source does not tell — a string that starts with `/`, as a `concat!` with CARGO_MANIFEST_DIR does, or
  a `join` after the first that goes up — has no key, and the program runs.
- the environment but for IGNORED, the limits of the process, the number of processors, the system, the umask, and the
  programs in STARTED by their content, since a tool that Nix rebuilds keeps its size and its mtime;
- this script and par_tests.py.

Where one of these can't be told, the program has no key, and it runs. Only a program that passed at once is kept, never a failure.
Nothing is kept if a file has changed while the programs ran, since nobody knows then which of the two contents a program saw.
AnTT's own cache is empty at the start of each run, as in the gate, so no result hangs on what an earlier run left there.

Not in the key: how busy the machine is, the memory — how much is free, and the limit antt takes as its default, nine
tenths of the machine's memory or, if that is less, of the control group's limit — the time, what lies in /tmp or in
cargo's folder for the tests' files, and the folders themselves by name and mode — a folder that comes to hold a cache,
as a __pycache__ does, is not a change a result hangs on, and the walk cannot tell one that matters from it.
"""

import concurrent.futures
import hashlib
import json
import os
import pathlib
import platform
import re
import shutil
import stat
import sys
import tempfile
import threading
import time

try:
    import resource
except ImportError:  # Windows
    resource = None

HERE = pathlib.Path(__file__).resolve().parent

# They differ from one shell to the next, and no test reads them. ANTT_CACHE_DIR is set here, for each run anew.
IGNORED = {
    "_",
    "ANTT_CACHE_DIR",
    "OLDPWD",
    "PWD",
    "SHLVL",
    "SSH_CLIENT",
    "SSH_CONNECTION",
    "SSH_TTY",
    "TERM_SESSION_ID",
    "XDG_SESSION_ID",
}
# The system's programs that tests start.
STARTED = ("bash", "kill", "mkfifo", "python3", "setfacl", "sh", "taskset", "timeout")

# A file that was written less than this long ago may be written once more and keep its time: a file system's clock has ticks.
TICK = 50_000_000
# How often the passes so far are written down, in seconds. Each time every file is looked at.
OFTEN = 20
# A pass that no run has asked for in this many days is removed.
DAYS = 30


def sum_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def hash_of(parts):
    """The hash of lists, texts and numbers. JSON marks where each ends, so no two of them read alike."""
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def state_of(path):
    """What changes when the file is written."""
    it = os.stat(path, follow_symlinks=False)
    return it.st_mtime_ns, it.st_ctime_ns, it.st_size, it.st_ino, it.st_mode


def look(root):
    """The state of each file below the folder, by its name from there. No link is followed."""
    found = {}

    def below(folder, inner):
        with os.scandir(folder) as entries:
            for entry in entries:
                name = inner + entry.name
                if not entry.is_dir(follow_symlinks=False):
                    found[name] = state_of(entry.path)
                elif name not in ("target", ".git") and entry.name != "__pycache__":
                    if not os.path.exists(entry.path + "/CACHEDIR.TAG"):
                        below(entry.path, name + "/")

    if os.path.isdir(root):
        below(root, "")
    elif os.path.lexists(root):
        found[""] = state_of(root)
    return found


class Tree:
    """A folder's files as they were at one moment."""

    def __init__(self, root):
        self.root = str(root)
        self.seen = look(self.root)
        while self.seen and time.time_ns() - max(it[1] for it in self.seen.values()) < TICK:
            time.sleep(TICK / 1e9)
            self.seen = look(self.root)
        names = sorted(self.seen)
        parts = [names[at : at + 100] for at in range(0, len(names), 100)]
        with concurrent.futures.ThreadPoolExecutor() as workers:
            each = workers.map(lambda part: [self.content(name) for name in part], parts)
            self.contents = dict(zip(names, (it for part in each for it in part), strict=True))

    def content(self, name):
        path, mode = os.path.join(self.root, name) if name else self.root, self.seen[name][4]
        if stat.S_ISLNK(mode):
            # What a link inside the folder leads to has a name of its own there.
            to = os.path.realpath(path)
            if os.path.commonpath([to, os.path.realpath(self.root)]) != os.path.realpath(self.root):
                raise ValueError(path + " leads out of " + self.root)
            return ["link", os.readlink(path)]
        if not stat.S_ISREG(mode):
            return ["other", mode]
        return ["file", bool(mode & 0o100), sum_of(path)]

    def is_the_same(self):
        return look(self.root) == self.seen


def is_a_tests_source(name):
    """Whether the .rs file lies in a package's tests/, and not in its src/."""
    above = name.split("/")[:-1]
    return "tests" in above and "src" not in above[: above.index("tests")]


# What of a source is no reading of a file at run time: comments, and names that the compiler alone reads.
COMPILED = re.compile(
    r'^\s*//.*$|#\[path\s*=\s*"[^"]*"\]|#\[ignore[^\n]*\]|\binclude(?:_str|_bytes)?!\s*\(\s*"[^"]*"',
    re.MULTILINE,
)
READS_SOURCES = re.compile(r'"(?:[^"\n]*[./])?rs"')
READS_TESTS_SOURCES = re.compile(r'\b(?:join|read\w*|open)\(\s*"(?:[^"\n]*/)?tests(?:/[^"\n]*\.rs)?"')
# A string that names a path going up three folders or more, as `join("../../..")` or a bare `"../../../x"` does: it
# may reach beside AnTT's folder, and key() tells which of them do. A string that starts with `/` may be a concat!
# with CARGO_MANIFEST_DIR, and where it points is not told from the source, so the program runs.
UP_PATH = re.compile(r'"([^"\n]*(?:\.\./){2}\.\.[^"\n]*)"')
# The strings the joins of a program name, in the order they are written. A join after the first that goes up composes
# with the ones before it a reach that no single string shows, as join("../..").join("../x") does, and the program runs.
JOINS = re.compile(r'\bjoin\(\s*"([^"\n]*)"')


def may_read(p):
    """What the program may read as texts, by its sources: whether AnTT's sources, whether those of tests, which paths
    beside its folder a string that goes up names, and whether it names such a path in a way the source does not tell.

    Cargo's compiler writes a program's sources into a file beside it. A source that names a file or an ending `.rs` counts as reading them all.
    """
    program = pathlib.Path(p["program"])
    rules = program.with_name(program.name.removesuffix(".exe") + ".d").read_text(encoding="utf-8")
    rule = next(line for line in rules.splitlines() if re.search(r"[^\\]: *\S", line))
    names = re.split(r"(?<!\\) +", re.split(r"(?<=[^\\]): +", rule, maxsplit=1)[1].strip())
    text = ""
    for name in names:
        if name.endswith(".rs"):
            path = pathlib.Path(p["root"], name.replace("\\ ", " "))
            text += COMPILED.sub("", path.read_text(encoding="utf-8")) + "\n"
    joins = JOINS.findall(text)
    above, unsure = set(), any(".." in it for it in joins[1:])
    for it in UP_PATH.findall(text):
        if it.startswith("/"):
            unsure = True  # A concat! with CARGO_MANIFEST_DIR: where it points is not told from the source.
        else:
            above.add(os.path.realpath(os.path.join(p["folder"], it)))
    return bool(READS_SOURCES.search(text)), bool(READS_TESTS_SOURCES.search(text)), sorted(above), unsure


def system():
    """What of the machine and of this process a test can see and that stays from run to run."""
    limits = []
    if resource:
        names = sorted(it for it in dir(resource) if it.startswith("RLIMIT_"))
        limits = [[it, *resource.getrlimit(getattr(resource, it))] for it in names]
    programs = []
    for name in (*STARTED, os.environ.get("PYTHON3")):
        found = shutil.which(name) if name else None
        real = os.path.realpath(found) if found else None
        # A tool that Nix rebuilds keeps its size and its mtime, so what tells two of them apart is the content.
        programs.append([name, real, sum_of(real) if real else None])
    ours = getattr(os, "sched_getaffinity", None)
    it = platform.uname()
    # The umask decides the mode of the files a program writes, so a change in it changes what a run can make.
    umask = os.umask(0)
    os.umask(umask)
    return [
        [it.system, it.release, it.version, it.machine],
        len(ours(0)) if ours else os.cpu_count(),
        limits,
        programs,
        umask,
    ]


class Store:
    def __init__(self, folder, programs):
        self.folder = pathlib.Path(folder).absolute()
        self.lock = threading.Lock()
        self.pending, self.written_at, self.changed = [], time.monotonic(), False
        self.trees, self.sums = {}, {}
        for root in {p["root"] for p in programs if "root" in p}:
            real, own = os.path.realpath(root), os.path.realpath(self.folder)
            inside = os.path.commonpath([own, real]) == real
            if inside and os.path.relpath(own, real).split(os.sep)[0] != "target":
                raise ValueError("%s lies among AnTT's files. Take a folder in target/, or one outside" % folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        for old in self.folder.glob("antt-cache-*"):
            if time.time() - old.stat().st_mtime > 86400:
                shutil.rmtree(old, ignore_errors=True)
        self.cache = tempfile.mkdtemp(prefix="antt-cache-", dir=self.folder)
        self.common = [
            [sum_of(HERE / it) for it in ("passed.py", "par_tests.py")],
            sorted([k, v] for k, v in os.environ.items() if k not in IGNORED),
            system(),
        ]

    def tree(self, root):
        with self.lock:
            if root not in self.trees:
                tree = Tree(root)
                sources = {k: v for k, v in tree.contents.items() if k.endswith(".rs")}
                tests = {k: v for k, v in sources.items() if is_a_tests_source(k)}
                data = {k: v for k, v in tree.contents.items() if k not in sources}
                # (a program that may read sources may also ask which there are)
                read = {k: "" if k in tests else v for k, v in sources.items()}
                self.trees[root] = tree, [hash_of(it) for it in (data, read, tests)]
            return self.trees[root]

    def sum(self, path):
        with self.lock:
            known = self.sums.get(path)
        if known is None:
            state = state_of(os.path.realpath(path))
            known = state, sum_of(path)
            with self.lock:
                self.sums[path] = known
        return known[1]

    def key(self, p):
        """The program's key, or None if it has to run."""
        try:
            sources, tests_sources, above, unsure = may_read(p)
            if unsure:
                return None  # It names a path up in a way the source does not tell; it runs.
            data, read, tests = self.tree(p["root"])[1]
            outside, root = [], os.path.realpath(p["root"])
            for path in above:
                shared = os.path.commonpath([path, root])
                if shared == path != root:
                    return None  # It may read anything beside AnTT's folder.
                if shared != root:
                    outside.append([path, self.tree(path)[1]])
            return hash_of(
                [
                    self.common,
                    [p["name"], p["folder"], p.get("arguments", []), self.sum(p["program"])],
                    [[it, self.sum(it)] for it in p["starts"]],
                    [data, read if sources else "", tests if tests_sources else "", outside],
                ]
            )
        except (OSError, ValueError, KeyError, StopIteration):
            return None

    @staticmethod
    def record(key, name):
        return (json.dumps({"passed": name, "key": key}) + "\n").encode()

    def has(self, key, name):
        """Whether the program passed with this key. A record that isn't whole says nothing."""
        try:
            if (self.folder / key).read_bytes() != self.record(key, name):
                return False
            os.utime(self.folder / key)
        except OSError:
            return False
        return True

    def keep(self, key, name):
        with self.lock:
            self.pending.append((key, name))
            if time.monotonic() - self.written_at > OFTEN:
                self.write_down()

    def is_the_same(self):
        try:
            return all(tree.is_the_same() for tree, _ in self.trees.values()) and all(
                state_of(os.path.realpath(path)) == state for path, (state, _) in self.sums.items()
            )
        except OSError:
            return False

    def write(self, name, content):
        """Puts a file into the store whole, whoever else writes to it."""
        handle, path = tempfile.mkstemp(prefix="draft-", dir=self.folder)
        with open(handle, "wb") as file:
            file.write(content)
        os.replace(path, self.folder / name)

    def write_down(self):
        """A store that can't be written costs time later, and changes no result."""
        self.changed = self.changed or not self.is_the_same()
        try:
            for key, name in [] if self.changed else self.pending:
                self.write(key, self.record(key, name))
        except OSError as e:
            print("   (not every pass could be kept: %s)" % e, file=sys.stderr)
        self.pending, self.written_at = [], time.monotonic()

    def failed_before(self):
        """The programs that failed when they last ran."""
        try:
            names = json.loads((self.folder / "failed.json").read_bytes())
            return {it for it in names if isinstance(it, str)}
        except (OSError, ValueError, TypeError):
            return set()

    def close(self, failed, ended):
        with self.lock:
            self.write_down()
        try:
            names = sorted(set(failed) | (self.failed_before() - set(ended)))
            self.write("failed.json", json.dumps(names).encode())
            for it in self.folder.iterdir():
                if re.fullmatch(r"[0-9a-f]{64}|draft-.*", it.name) and time.time() - it.stat().st_mtime > DAYS * 86400:
                    it.unlink(missing_ok=True)
        except OSError as e:
            print("   (the store could not be put in order: %s)" % e, file=sys.stderr)
        shutil.rmtree(self.cache, ignore_errors=True)
        if self.changed:
            print("   (files changed while the programs ran, so the passes since then are not kept)")
