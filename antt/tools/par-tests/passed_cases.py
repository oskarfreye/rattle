# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""The cases of `par_tests.py run --passed FOLDER`, which `par_tests.py --cases` runs. Shell scripts stand in for AnTT's programs, and a
small folder for AnTT's. Each stand-in writes its name into one file when it starts, so a case can say which programs did."""

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
RUN = [sys.executable, str(HERE / "par_tests.py"), "run"]


class Room:
    """AnTT's folder, its programs and a store."""

    def __init__(self, folder):
        self.folder = pathlib.Path(folder)
        self.root = self.folder / "antt"
        self.store = self.folder / "store"
        self.started = self.folder / "started"
        self.antt = self.script("built/antt", "echo a checker")
        self.write("lib/Nat.antt", "one")
        self.write("crates/a/src/lib.rs", "// one")
        self.programs = []

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def script(self, name, body):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
        return path

    def add(self, name, body="exit 0", source="fn main() {}"):
        """A test program, with its source and the file in which the compiler names that."""
        self.write("crates/a/tests/%s.rs" % name, source)
        program = self.script("built/" + name, "echo %s >> %s\n%s" % (name, self.started, body))
        (self.folder / ("built/%s.d" % name)).write_text("%s: crates/a/tests/%s.rs\n\ncrates/a/tests/%s.rs:\n" % (program, name, name))
        self.programs.append(
            {
                "name": "a:" + name,
                "shown": "tests/%s.rs" % name,
                "rerun": "-p a --test " + name,
                "program": str(program),
                "folder": str(self.root / "crates/a"),
                "root": str(self.root),
                "starts": [str(self.antt)],
            }
        )

    def command(self, *more, store=True):
        listed = self.folder / "list.json"
        listed.write_text(json.dumps(self.programs))
        return [*RUN, str(listed), "--pool", "1", *(["--passed", str(self.store)] if store else []), *more]

    def names(self):
        """Which programs started since the last question, in order."""
        names = self.started.read_text().split() if self.started.exists() else []
        self.started.unlink(missing_ok=True)
        return names

    def run(self, *more, store=True, **variables):
        """The exit status, the programs that started, and what was said."""
        done = subprocess.run(
            self.command(*more, store=store),
            env={**os.environ, **variables},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        return done.returncode, self.names(), done.stdout

    def records(self):
        return [it for it in self.store.iterdir() if re.fullmatch("[0-9a-f]{64}", it.name)]


def cases(expect):
    for case in (what_changes, failures, damage, two_runs, in_doubt, escapes, late_tool, umask_case, tool_content, the_gate):
        with tempfile.TemporaryDirectory() as folder:
            case(Room(folder), expect)


def what_changes(room, expect):
    for name in ("one", "two"):
        room.add(name)
    room.add("reads", source='fn main() { read("crates/a/src/lib.rs"); }')
    every = ["one", "two", "reads"]
    status, started, said = room.run()
    expect("--passed: the first run starts every program", (status, started) == (0, every))
    status, started, said = room.run()
    expect("a second run with nothing changed starts none", (status, started) == (0, []))
    expect("and it says so", "3 of 3 passed before" in said and "   0 test programs" in said)

    room.script("built/two", "echo two >> %s; exit 0" % room.started)
    expect("a changed test program starts alone", room.run()[1] == ["two"])
    room.write("crates/a/tests/two.rs", "fn main() { }")
    expect("a changed source of a test starts none that doesn't read it", room.run()[1] == [])
    room.write("crates/a/src/lib.rs", "// two")
    expect("a changed source starts the program that reads sources", room.run()[1] == ["reads"])

    old = room.antt.read_text()
    room.script("built/antt", "echo another checker")
    expect("with another checker, none is taken from the store", room.run()[1] == every)
    room.antt.write_text(old)
    expect("with the first checker again, its passes count again", room.run()[1] == [])

    room.write("lib/Nat.antt", "two")
    expect("a changed data file starts every program", room.run()[1] == every)
    room.write("lib/Nat.antt", "one")
    expect("a data file written anew with the old content starts none", room.run()[1] == [])
    room.write("lib/New.antt", "")
    expect("a new data file starts every program", room.run()[1] == every)
    (room.root / "lib/New.antt").rename(room.root / "lib/Named.antt")
    expect("so does a new name for it", room.run()[1] == every)
    (room.root / "lib/Named.antt").chmod(0o755)
    expect("and that it can be started", room.run()[1] == every)
    room.write("target/CACHEDIR.TAG", "")
    room.write("tools/__pycache__/a.pyc", "")
    expect("what cargo and Python write there starts none", room.run()[1] == [])

    expect("another variable starts every program", room.run(ANTT_ORACLE_JOBS="3")[1] == every)
    expect("a variable of the shell alone starts none", room.run(SHLVL="7")[1] == [])
    names = room.folder / "ignored.txt"
    names.write_text("[a:one]\nm::a\n")
    room.script("built/one", 'echo "one$*" >> %s; echo "m::a: test"' % room.started)
    room.run("--ignored", str(names))
    started = room.run("--ignored", str(names))[1]
    room.script("built/one", 'echo "one$*" >> %s; echo "m::a: test"; echo "m::b: test"' % room.started)
    room.run("--ignored", str(names))
    names.write_text("[a:one]\nm::b\n")
    other = room.run("--ignored", str(names))[1]
    expect("a program that is to run another test starts", any("m::b" in it for it in other))
    expect("other arguments are another key, and passes of both are kept", started == ["one--list", "--ignored", "--format", "terse"])
    room.add("cache", 'test -d "$ANTT_CACHE_DIR" && test -z "$(ls "$ANTT_CACHE_DIR")" && touch "$ANTT_CACHE_DIR/a"; exit $?')
    first = room.run()[0]
    room.script("built/cache", "test -z \"$(ls \"$ANTT_CACHE_DIR\")\"; exit $?")
    expect("AnTT's own cache is empty at the start of each run", (first, room.run()[0]) == (0, 0))


def failures(room, expect):
    room.add("fine")
    room.add("bad", "test -e %s" % (room.folder / "mended"))
    calm = 'echo "---- m::a stdout ----"; echo "[needs a calm machine]"; echo "test result: FAILED. 0 passed; 1 failed;"; exit 101'
    room.add("calm", '[ "$1" ] && { echo "ok. 1 passed;"; exit 0; }; ' + calm)
    status, started, _ = room.run()
    expect("a failure fails the run with --passed too", status == 1 and started == ["fine", "bad", "calm", "calm"])
    status, started, _ = room.run()
    expect("a failure is not kept, nor a program that passed only alone", (status, started) == (1, ["bad", "calm", "calm"]))
    room.write("lib/Nat.antt", "two")
    expect("the program that failed starts first in the next run", room.run()[1] == ["bad", "fine", "calm", "calm"])
    (room.folder / "mended").touch()
    expect("it is kept once it passes", room.run()[0] == 0 and "bad" not in room.run()[1])
    room.write("lib/Nat.antt", "three")
    expect("and then no longer starts first", room.run()[1] == ["fine", "bad", "calm", "calm"])
    room.programs = room.programs[:1]
    (room.store / "failed.json").write_text('["a:bad"]')
    room.run()
    expect("a run without a failed program does not forget it", "a:bad" in (room.store / "failed.json").read_text())


def damage(room, expect):
    for name in ("one", "two"):
        room.add(name)
    room.run()
    whole = [it.read_bytes() for it in room.records()]
    for what, contents in (
        ("cut short", [it[:-9] for it in whole]),
        ("empty", [b"", b""]),
        ("swapped", whole[::-1]),
        ("of other bytes", [b"\xff\x00[[[[", b'{"passed": true}\n']),
    ):
        for record, content in zip(room.records(), contents, strict=True):
            record.write_bytes(content)
        (room.store / "failed.json").write_bytes(contents[0])
        status, started, _ = room.run()
        expect("records that are %s say nothing" % what, (status, started) == (0, ["one", "two"]))
        expect("and are made whole again", room.run()[1] == [])
    for record in room.records():
        record.unlink()
        record.mkdir()
    status, started, said = room.run()
    expect("a store that can't be written changes no result", (status, started) == (0, ["one", "two"]) and "Traceback" not in said)


def two_runs(room, expect):
    for name in ("one", "two", "three"):
        room.add(name, "sleep 0.1")
    both = [subprocess.Popen(room.command(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for _ in range(2)]
    said = [it.communicate()[0] for it in both]
    expect("two runs at once both pass", [it.returncode for it in both] == [0, 0] and "Traceback" not in "".join(said))
    room.names()
    expect("and leave a store that holds", room.run()[1] == [] and len(room.records()) == 3)
    expect("with nothing else in it", {it.name for it in room.store.iterdir()} - {it.name for it in room.records()} == {"failed.json"})


def in_doubt(room, expect):
    room.add("known")
    room.add("unknown")
    (room.folder / "built/unknown.d").unlink()
    room.add("above", source='fn main() { root().join("../../..") }')
    room.add("beside", source='fn main() { root().join("../../../docs/a") }')
    beside = room.folder / "docs/a"
    beside.parent.mkdir()
    beside.write_text("one")
    room.run()
    always = ["unknown", "above"]
    expect("a program whose sources aren't known, or that may read anything, starts each time", room.run()[1] == always)
    beside.write_text("two")
    expect("a changed file outside AnTT's folder starts the program that names it", room.run()[1] == [*always, "beside"])
    for p in room.programs:
        del p["starts"]
    expect("a list that doesn't say which programs of AnTT's there are starts all", len(room.run()[1]) == 4)

    room.programs = []
    room.add("writes", "echo again >> %s" % (room.root / "lib/Nat.antt"))
    said = room.run()[2]
    expect("if a file changes while the programs run, nothing is kept", "not kept" in said and room.run()[1] == ["writes"])
    room.store = room.root / "lib/store"
    status, started, _ = room.run()
    expect("a store among AnTT's files: status 2", (status, started) == (2, []) and not room.store.exists())
    room.store = room.root / "target/store"
    expect("a store in target/ is fine", room.run()[0] == 0)


def escapes(room, expect):
    room.add("concat", source='fn main() { concat!(env!("CARGO_MANIFEST_DIR"), "/../../../docs/concat"); }')
    room.add("chained", source='fn main() { join("../..").join("../x"); }')
    room.add("bare", source='fn main() { read("../../../docs/bare"); }')
    bare = room.folder / "docs/bare"
    bare.parent.mkdir()
    bare.write_text("one")
    room.run()
    always = ["concat", "chained"]
    expect("a path up named by a concat! with CARGO_MANIFEST_DIR, or by a join after the first that goes up, runs each time", room.run()[1] == always)
    bare.write_text("two")
    expect("a bare path up beside AnTT's folder is keyed by what lies there", room.run()[1] == [*always, "bare"])


def late_tool(room, expect):
    bin_dir = room.folder / "bin"
    bin_dir.mkdir()
    path = str(bin_dir)
    room.add("one")
    room.add("two")
    every = ["one", "two"]
    expect("with the folder on the PATH but the tool not in it, the first run starts every program", room.run(PATH=path)[1] == every)
    tool = bin_dir / "setfacl"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    expect("a tool that appears later in a folder on the PATH starts the programs again", room.run(PATH=path)[1] == every)


def umask_case(room, expect):
    room.add("one")
    old = os.umask(0o022)
    try:
        room.run()
        os.umask(0o077)
        started = room.run()[1]
    finally:
        os.umask(old)
    expect("a changed umask starts the programs again", started == ["one"])


def tool_content(room, expect):
    bin_dir = room.folder / "bin"
    bin_dir.mkdir()
    path = str(bin_dir)
    room.add("one")
    tool = bin_dir / "setfacl"
    first = "#!/bin/sh\nexit 0\n"
    tool.write_text(first)
    tool.chmod(0o755)
    room.run(PATH=path)
    second = "#!/bin/sh\nexit 1\n"
    seen = tool.stat()
    tool.write_text(second)
    os.utime(tool, ns=(seen.st_atime_ns, seen.st_mtime_ns))
    expect("a tool of the same size and time but other content starts the programs again", len(second) == len(first) and room.run(PATH=path)[1] == ["one"])


def the_gate(room, expect):
    for name in ("one", "two"):
        room.add(name)
    room.run()
    before = {it.name: it.read_bytes() for it in room.store.iterdir()}
    status, started, said = room.run(store=False)
    expect("without --passed every program starts, whatever a store holds", (status, started) == (0, ["one", "two"]) and "--passed" not in said)
    expect("and the store stays as it was", before == {it.name: it.read_bytes() for it in room.store.iterdir()})

    antt = HERE.parents[1]
    gate = (antt / "devloop.sh").read_text(encoding="utf-8").replace("\\\n", " ")
    runs = [line for line in gate.splitlines() if re.match(r"\s*python3 \S*par_tests\.py run ", line)]
    known = {"--pool", "--without", "--ignored"}
    expect("devloop.sh runs the programs once, with options that leave none out", len(runs) == 1 and set(re.findall(r"--[a-z]+", runs[0])) <= known)
    files = [antt / "devloop.sh"]
    for folder in (".github", "tools/ci", "tools/hooks"):
        files += [it for it in (antt.parent / folder).rglob("*") if it.suffix in (".yml", ".yaml", ".sh", ".py")]
    wrong = [str(it) for it in files if "--passed" in it.read_text(encoding="utf-8")]
    expect("no gate and no job of CI names the option: " + " ".join(wrong), not wrong)
