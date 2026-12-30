#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Runs ../windows.sh in a small tree in a temporary folder, with a stand-in for the compiler and for what it makes.

It checks that each of them runs under $RUN_UNDER, that no link which they leave is followed, and that the check of the imports
takes no more work than the files are long. Needs bash and GNU tools."""

import os
import resource
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

COMPILER = r"""#!/usr/bin/env python3
import os, shutil, sys
args = sys.argv[1:]
step, out = args[0], args[args.index("--output") + 1]
tmp, mode = os.environ["TMPDIR_OF_TEST"], os.environ.get("MODE", "")
if not os.environ.get("WRAPPED"):
    open(tmp + "/unwrapped", "a").write(step + "\n")
def link(at, to):
    if os.path.lexists(at):
        os.remove(at)
    os.symlink(to, at)
if step == "link":
    shutil.copy(tmp + "/linker", out)
    sys.exit()
open(out, "w").write('{"owner":{"kind":"trait"}} of ' + os.path.basename(out) + "\n")
folder = os.path.dirname(out)
if mode == "contracts" and step == "contract-list":
    link(tmp + "/out/std/contracts.jsonl", tmp + "/victim")
if mode == "baseline" and out.endswith("/baseline/std.object"):
    link(folder + "/core.interface", tmp + "/private")
if mode == "last" and out.endswith("std.optimized"):
    link(tmp + "/out/SHA256SUMS", tmp + "/victim")
    link(tmp + "/out/rattle_host.dll", tmp + "/victim")
if mode == "std" and out.endswith("std.optimized"):
    link(folder + "/core.bodies", tmp + "/private")
"""

LINKER = """#!/bin/sh
[ "$WRAPPED" ] || echo link_windows >> "$TMPDIR_OF_TEST/unwrapped"
while [ "$1" != --output ]; do shift; done
cp "$TMPDIR_OF_TEST/exe" "$2"
"""


def image(exports=(), imports=(), alias=0):
    """A PE file with what windows.sh reads: one section at RVA 0x1000 that holds the two tables. `alias` more imports
    name the first name again."""
    body = bytearray(0x100)

    def put(data):
        at = 0x1000 + len(body)
        body.extend(data)
        return at

    export = import_ = 0
    if exports:
        names = [put(n.encode() + b"\0") for n in exports]
        table = put(struct.pack(f"<{len(names)}I", *names))
        export = put(struct.pack("<IIHHIIIIIII", 0, 0, 0, 0, 0, 1, len(names), len(names), 0, table, 0))
    if imports:
        dll = put(b"rattle_host.dll\0")
        entries = [put(b"\0\0" + n.encode() + b"\0") for n in imports]
        entries += entries[:1] * alias
        lookup = put(struct.pack(f"<{len(entries) + 1}Q", *entries, 0))
        import_ = put(struct.pack("<IIIII", lookup, 0, 0, dll, lookup) + bytes(20))
    head = bytearray(0x200)
    struct.pack_into("<I", head, 0x3C, 0x40)
    head[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<H", head, 0x46, 1)
    struct.pack_into("<H", head, 0x54, 240)
    struct.pack_into("<IIII", head, 0x58 + 112, export, 40 if export else 0, import_, 40 if import_ else 0)
    struct.pack_into("<IIII", head, 0x58 + 240 + 8, len(body), 0x1000, len(body), 0x200)
    return bytes(head + body)


class Windows(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "rattle"
        (self.root / "bootstrap").mkdir(parents=True)
        for script in ("windows.sh", "steps.sh"):
            shutil.copy(HERE.parent / script, self.root / "bootstrap")
        self.write(self.root / "bazel/rust.bzl", '"-Cdebuginfo=0"\n')
        libraries = "core os access heap global alloc std".split()
        for folder in [f"library/{n}" for n in libraries] + ["compiler/cli/rattle", "compiler/cli/link_windows"]:
            deps = [f'    "//library/{n}",\n' for n in libraries[1:-1]] if folder == "library/std" else []
            self.write(self.root / folder / "BUILD.bazel", "".join(deps))
            self.write(self.root / folder / "src/lib.rt", "")
        self.write(self.root / "build/compiler/cli/source-hash/src/lib.rt", "")
        for name, text in (("build/cargo/release/antt", ""), ("../compiler", COMPILER), ("../linker", LINKER),
                           ("../wrap", '#!/bin/sh\nWRAPPED=1 exec "$@"\n')):
            self.write(self.root / name, text)
            (self.root / name).chmod(0o755)
        self.exe = image(imports=["one"])
        self.dll = image(exports=["one", "two"])
        self.write(self.tmp / "victim", "kept\n")
        self.write(self.tmp / "private", "secret\n")

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def windows(self, mode="", memory=None):
        (self.tmp / "exe").write_bytes(self.exe)
        (self.tmp / "dll").write_bytes(self.dll)
        env = dict(os.environ, RATTLE=str(self.tmp / "compiler"), OUT=str(self.tmp / "out"), RUN_UNDER=str(self.tmp / "wrap"),
                   TMPDIR_OF_TEST=str(self.tmp), MODE=mode)
        env.pop("WRAPPED", None)
        return subprocess.run(["bash", str(self.root / "bootstrap/windows.sh"), str(self.tmp / "dll")], env=env,
                              capture_output=True, text=True, timeout=120,
                              preexec_fn=memory and (lambda: resource.setrlimit(resource.RLIMIT_AS, (memory, memory))))

    def test_every_step_runs_under_run_under_and_the_result_is_whole(self):
        done = self.windows()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((self.tmp / "unwrapped").exists(), (self.tmp / "unwrapped").exists() and (self.tmp / "unwrapped").read_text())
        out = self.tmp / "out"
        self.assertEqual((out / "rattle_host.dll").read_bytes(), self.dll)
        lines = (out / "std/contracts.jsonl").read_text().splitlines()
        self.assertEqual([line.split()[-1] for line in lines],
                         [f"{n}.contracts" for n in "core global os access heap alloc std".split()])
        self.assertEqual((out / "std/contracts.jsonl").stat().st_mode, (out / "std/core.bodies").stat().st_mode)

    def test_a_link_that_the_compiler_left_is_not_followed(self):
        for mode in ("contracts", "baseline", "last", "std"):
            with self.subTest(mode=mode):
                shutil.rmtree(self.tmp / "out", ignore_errors=True)
                done = self.windows(mode)
                self.assertEqual((self.tmp / "victim").read_text(), "kept\n", done.stderr)
                std = self.tmp / "out/std"
                if done.returncode == 0:
                    for file in std.iterdir():
                        self.assertFalse(file.is_symlink(), file)
                        self.assertNotIn("secret", file.read_text(), file)
                    self.assertFalse((self.tmp / "out/rattle_host.dll").is_symlink())
                if mode in ("baseline", "std"):
                    self.assertNotEqual(done.returncode, 0)
                    self.assertIn("is not a plain file", done.stderr)

    def test_imports_that_name_the_same_bytes_are_bounded(self):
        # One long name, named 20,000 times: read each time, that is 2 GB.
        self.exe = image(imports=["n" * 100_000], alias=20_000)
        self.dll = image(exports=["n" * 100_000])
        done = self.windows(memory=1 << 30)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        self.assertIn("imports 20001 of the 1 functions", done.stdout)

    def test_the_dlls_own_imports_are_not_read(self):
        self.dll = image(exports=["one"], imports=["n" * 100_000], alias=20_000)
        done = self.windows(memory=1 << 30)
        self.assertEqual(done.returncode, 0, done.stderr[-500:])


if __name__ == "__main__":
    unittest.main()
