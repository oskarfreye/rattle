#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Keep the results of Bazel's steps, so that no checkout on this machine does the same step twice. Off until you turn it on.

    python3 tools/cache.py on                  # in every worktree of this clone; a new worktree needs it again
    python3 tools/cache.py on --limit 4G       # the size that the folder shrinks back to (default 8G)
    python3 tools/cache.py off                 # take the setting out again; the folder stays
    python3 tools/cache.py off --delete        # and delete the folder
    python3 tools/cache.py off --here          # only in this worktree
    python3 tools/cache.py status

It writes four lines into `rattle/user.bazelrc`, which Git ignores and which the workspaces of `rattle/` and `stack/` read. Your
own lines there stay. A step's result is found again by the hash of the compiler, the command and every file that the step reads.

Bazel names what it took: `N disk cache hit` in its last lines. Those steps were not checked in that run. For a verdict that rests
on no kept result, run `bazel clean` and then build with `--disk_cache= --remote_cache= --define checked=off`.

The folder is a trust boundary: Bazel takes what is in it under the name its key gives and does not check a kept file against
the key, so a kept result is only as good as the folder — whoever can write to it can make a build take a forged result, a
proof among them. This tool cannot fix that; it is Bazel's disk cache. The kit guard only catches a cache that is still
switched on in the two rc files it reads when the kit is packed; a cache in `~/.bazelrc` or on the command line is out of
its sight, and the clean build without a cache is the real condition for a release.
"""
import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = "~/.cache/rattle/bazel"      # Bazel reads the ~ too
LIMIT = "8G"
FIRST = "# tools/cache.py wrote this line and those down to its last one; `python3 tools/cache.py off` takes them out."
LAST = "# tools/cache.py: last line"
BLOCK = re.compile(rf"^{re.escape(FIRST)}\n.*?^{re.escape(LAST)}\n", re.M | re.S)
OWN = re.compile(r"^\s*[\w:-]+\s.*--(disk_cache|remote_cache|experimental_disk_cache_gc_\w+)\b", re.M)


def block(limit):
    # The step caches of antt would be most of the folder, and no other step reads them (rattle/README.md, "Less disk"). They are
    # part of a step's key, so every checkout has to leave them out. The rc names the folder expanded: Bazel would expand a ~ from
    # the account's passwd home and this tool from $HOME, and with a HOME of its own the two would be different folders.
    folder = Path(FOLDER).expanduser()
    return "\n".join([
        FIRST,
        f"build --disk_cache={folder}",
        f"build --experimental_disk_cache_gc_max_size={limit}",
        "build --experimental_disk_cache_gc_idle_delay=1m",
        "build --define=step_caches=drop",
        LAST, ""])


def without(text):
    return BLOCK.sub("", text)


def turned_on(text, limit):
    """The file with our lines at its end, once."""
    rest = without(text)
    if own := OWN.search(rest):
        raise ValueError(f"your own line sets a cache already: {own.group().strip()}")
    return rest + ("\n" if rest and not rest.endswith("\n") else "") + block(limit)


def worktrees(root):
    listed = subprocess.run(["git", "worktree", "list", "--porcelain", "-z"], cwd=root, check=True, capture_output=True).stdout.decode()
    paths = [Path(line.removeprefix("worktree ")) for line in listed.split("\0") if line.startswith("worktree ")]
    return [path for path in paths if (path / "rattle/MODULE.bazel").is_file()]


def read(rc):
    return rc.read_text(encoding="utf-8") if rc.exists() else ""


def write(rc, text):
    if text:
        rc.write_text(text, encoding="utf-8", newline="\n")
    else:
        rc.unlink(missing_ok=True)


def gigabytes(folder):
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) / 1e9


def main(argv, root=ROOT, platform=sys.platform):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["on", "off", "status"])
    parser.add_argument("--here", action="store_true", help="only this worktree")
    parser.add_argument("--limit", default=LIMIT, help=f"a number and M or G (default {LIMIT})")
    parser.add_argument("--delete", action="store_true", help="with off: also delete the kept results")
    args = parser.parse_args(argv)
    if not platform.startswith("linux"):
        print("Rattle's Bazel builds run on Linux; on Windows, run this inside WSL", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[1-9][0-9]*[MG]", args.limit):
        parser.error("--limit is a number and M or G, like 8G")
    if args.delete and (args.what != "off" or args.here):
        parser.error("--delete goes with off, for all worktrees")

    folder = Path(FOLDER).expanduser()
    status = 0
    for tree in [root] if args.here else worktrees(root):
        rc = tree / "rattle/user.bazelrc"
        try:
            if args.what == "on":
                write(rc, turned_on(read(rc), args.limit))
            elif args.what == "off":
                text = without(read(rc))
                write(rc, text)
                if own := OWN.search(text):
                    print(f"{tree}: a line still sets a cache: {own.group().strip()!r}; the cache is on until that line is out", file=sys.stderr)
                    status = 1
        except ValueError as e:
            print(f"{tree}: left alone, {e}", file=sys.stderr)
            status = 1
        print(f"{tree}: {'on' if OWN.search(read(rc)) else 'off'}")
    if args.what == "on":
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
    if args.delete:
        shutil.rmtree(folder, ignore_errors=True)
    print(f"{folder}: {gigabytes(folder):.1f} GB kept" if folder.is_dir() else f"{folder}: nothing kept")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
