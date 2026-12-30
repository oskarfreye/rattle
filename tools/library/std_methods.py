#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Lists the public inherent methods that Rust's standard library has and ours lacks (A), and the other way round (B).

    python3 tools/library/std_methods.py --rustdoc DIR --contracts DIR --rust-version TEXT --output FILE.rt [--report FILE]
    python3 tools/library/std_methods.py --check FILE           the file is well formed, sorted and has no repeats

DIR of `--rustdoc` holds `core.json`, `alloc.json` and `std.json`, as rustdoc writes them (README.md says how). DIR of
`--contracts` holds `core.contracts`, `alloc.contracts` and `std.contracts`, which `rattle contract-list` writes for
each library crate (`make-std.sh` makes them). The output has one line for each pair, `A TYPE NAME` or `B TYPE NAME`,
sorted, in a Rattle file of `//` lines that say which Rust the list is about and one constant, which `rattle lint` reads
(`std_name_collision`, in `compiler/cli/rattle/src/lint/std_names.rt`).

A type is named by its last path segment (`Vec`, `String`, `u8`, `[]` for a slice, `[;]` for an array, `*const` and
`*mut` for a raw pointer), since the two libraries put some types in other modules. A name that two different types
have on either side (`Iter`, `Error`) is left out, so the lint stays quiet about it. Only a method that is `pub` in ours
and stable in Rust counts (a deprecated one too, since it still wins). The lint is about inherent methods, which beat every
trait's. A third kind of line, `T TYPE NAME TRAIT`, says that ours has the inherent method NAME where Rust has it only
as a method of the trait TRAIT: an `impl TRAIT for TYPE` of the program then loses to the library's own, silently.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

CRATES = ("core", "alloc", "std")
HEADER = "// std-methods v1"
# Types whose methods rustdoc's JSON doesn't show completely (`io::Error` has none of `new`, `other`, `from_raw_os_error`).
IN_DOUBT = {"Error"}


def is_public_path(path: str) -> bool:
    """False for a path that goes through a module that only the libraries themselves use, or a dialect's wrapper."""
    return not {"sys", "lang", "imp", "private", "internal"} & set(path.split("::"))


def rust_key(type_: dict, paths: dict) -> tuple[str, str] | None:
    """(bare name, full path) of the type of a rustdoc impl's `for`, or None for a type that the lint doesn't know."""
    if "resolved_path" in type_:
        found = type_["resolved_path"]
        path = paths.get(str(found.get("id")))
        full = "::".join(path["path"]) if path else found["path"]
        return full.rsplit("::", 1)[-1], full
    if "primitive" in type_:
        return type_["primitive"], type_["primitive"]
    if "slice" in type_:
        return "[]", "[]"
    if "array" in type_:
        return "[;]", "[;]"
    if "raw_pointer" in type_:
        name = "*mut" if type_["raw_pointer"]["is_mutable"] else "*const"
        return name, name
    return None


def ours_key(text: str) -> tuple[str, str] | None:
    """The same for the resolved type of a `contract-list` owner."""
    text = text.strip()
    if text.startswith("*const"):
        return "*const", "*const"
    if text.startswith("*mut"):
        return "*mut", "*mut"
    if text.startswith("["):
        return ("[;]", "[;]") if ";" in text else ("[]", "[]")
    if text.startswith("&") or text.startswith("(") or text.startswith("fn") or text.startswith("dyn"):
        return None
    text = re.sub(r"<.*$", "", text)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_:]*", text):
        return None
    return text.rsplit("::", 1)[-1], text


def rust_methods(directory: Path) -> tuple[set, dict, dict]:
    """{(bare name, method)}, {bare name: {full paths}} and {(bare name, method): {traits}}."""
    methods, where = set(), collections.defaultdict(set)
    of_traits = collections.defaultdict(set)
    for crate in CRATES:
        data = json.loads((directory / f"{crate}.json").read_text(encoding="utf-8"))
        index, paths = data["index"], data["paths"]
        for item in index.values():
            inner = item["inner"]
            impl = inner.get("impl") if isinstance(inner, dict) else None
            if not impl or item.get("crate_id") != 0:
                continue
            key = rust_key(impl["for"], paths)
            if key is None:
                continue
            if impl["trait"] is not None:
                trait = impl["trait"]["path"].rsplit("::", 1)[-1]
                for id_ in impl["items"]:
                    method = index.get(str(id_))
                    if method is not None and "function" in method["inner"]:
                        of_traits[(key[0], method["name"])].add(trait)
                continue
            found = False
            for id_ in impl["items"]:
                method = index.get(str(id_))
                if method is None or "function" not in method["inner"] or method["visibility"] != "public":
                    continue
                stability = method.get("stability")
                if not stability or not isinstance(stability["level"], dict) or "stable" not in stability["level"]:
                    continue
                methods.add((key[0], method["name"]))
                found = True
            if found and is_public_path(key[1]):
                where[key[0]].add(key[1])
    return methods, where, of_traits


def our_methods(directory: Path) -> tuple[set, dict, set]:
    methods, where, of_traits = set(), collections.defaultdict(set), set()
    for crate in CRATES:
        for line in (directory / f"{crate}.contracts").read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            owner = row.get("owner")
            if row.get("reason") != "function" or not owner or owner["kind"] != "impl" or row["test_only"]:
                continue
            key = ours_key(owner["type"])
            if key is None:
                continue
            if owner.get("trait"):
                of_traits.add((key[0], row["name"]))
                continue
            if row["visibility"] == "pub" and row["exported"]:
                methods.add((key[0], row["name"]))
                if is_public_path(key[1]):
                    where[key[0]].add(key[1])
    return methods, where, of_traits


def compare(rust_dir: Path, ours_dir: Path) -> tuple[list[str], list[str]]:
    theirs, their_where, their_traits = rust_methods(rust_dir)
    ours, our_where, our_traits = our_methods(ours_dir)
    # A name that means two types on one side can't be told from the other side's.
    def several(where: dict, name: str) -> bool:
        return len({"::".join(p.split("::")[1:]) for p in where.get(name, ())}) > 1

    unclear = {name for name in set(their_where) | set(our_where) if several(their_where, name) or several(our_where, name)}
    shared = {name for name in their_where if name in our_where} - unclear - IN_DOUBT
    # Ours has it as a trait's method: a program's own trait then makes the call ambiguous, which is refused, not silent.
    rows = [f"A {t} {m}" for (t, m) in sorted(theirs - ours) if t in shared and (t, m) not in our_traits]
    for (t, m) in sorted(ours - theirs):
        if t not in shared:
            continue
        traits = sorted(their_traits.get((t, m), ()))
        rows += [f"T {t} {m} {trait}" for trait in traits] if traits else [f"B {t} {m}"]
    rows = sorted(set(rows))
    report = [f"types only in Rust: {sorted(set(their_where) - set(our_where))}"]
    report.append(f"types only in ours: {sorted(set(our_where) - set(their_where))}")
    report.append(f"left out as unclear: {sorted(unclear)}")
    return rows, report


def render(rows: list[str], version: str) -> str:
    lines = [
        HEADER,
        "// Copyright 2026 Open Rattle contributors",
        "// SPDX-License-Identifier: Apache-2.0",
        "//",
        "// Made by `tools/library/std_methods.py`, never by hand. It lists the public inherent methods of `core`, `alloc`",
        "// and `std` that differ between Rust and ours:",
        "//   A TYPE NAME: Rust's std has this and ours lacks it.",
        "//   B TYPE NAME: ours has it and Rust's lacks it.",
        "//   T TYPE NAME TRAIT: ours has it inherent, and Rust has it only as a method of TRAIT.",
        f"// Rust: {version}",
        "",
        f"pub const ROWS: [&str; {len(rows)}] = [",
    ]
    lines += [f'    "{row}",' for row in rows]
    return "\n".join(lines + ["];", ""])


def check(path: Path) -> int:
    text = path.read_text(encoding="utf-8")
    rows = re.findall(r'^    "(.*)",$', text, re.MULTILINE)
    if not text.startswith(HEADER):
        print("no header", file=sys.stderr)
        return 1
    if f"[&str; {len(rows)}]" not in text:
        print("the length is not the number of rows", file=sys.stderr)
        return 1
    if rows != sorted(set(rows)):
        print("not sorted or has repeats", file=sys.stderr)
        return 1
    pattern = r"([AB] \S+ [A-Za-z_][A-Za-z0-9_]*|T \S+ [A-Za-z_][A-Za-z0-9_]* [A-Za-z_][A-Za-z0-9_]*)"
    if not all(re.fullmatch(pattern, row) for row in rows):
        print("a line is malformed", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rustdoc", type=Path)
    parser.add_argument("--contracts", type=Path)
    parser.add_argument("--rust-version", default="unknown")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--check", type=Path)
    arguments = parser.parse_args()
    if arguments.check:
        return check(arguments.check)
    rows, report = compare(arguments.rustdoc, arguments.contracts)
    text = render(rows, arguments.rust_version)
    (arguments.output.write_text(text, encoding="utf-8") if arguments.output else sys.stdout.write(text))
    if arguments.report:
        arguments.report.write_text("\n".join(report) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
