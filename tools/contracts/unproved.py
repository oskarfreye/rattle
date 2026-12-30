#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Lists named `fn` declarations covered by `unproved` modules or `proved = False` in rattle/library.

    python3 -B tools/contracts/unproved.py          # print a summary by crate and region
    python3 -B tools/contracts/unproved.py --list   # print each counted (crate, region, file, fn, count)
    python3 -B tools/contracts/unproved.py --check  # fail on any drift from tools/contracts/unproved.txt
    python3 -B tools/contracts/unproved.py --write  # shrink tools/contracts/unproved.txt (never adds or raises)

Reads each production library rule in `rattle/library/*/BUILD.bazel` without building the compiler.
A `rattle_library` with `proved = False` covers every `.rt` file under its `src/` directory.
Each name in `unproved = [...]` covers that module path (and any nested submodules), including private
helpers, inline `mod` blocks, macro templates (counted once), and platform variants such as `*.windows.rt`.

`tools/contracts/unproved.txt` is a sorted lockfile with one row per `(crate, region, file, name)`:

    crate | region | file | name | count | reason

`--check` fails if a new function appears, an existing name's count increases, a reason is missing, the
lockfile is unsorted or malformed, or any recorded entry is stale or has an excess count. `--write` only
shrinks stale entries and excess counts; it never adds new entries or raises counts.
"""

from __future__ import annotations

import argparse
import ast
from collections import Counter
from dataclasses import dataclass, field
import os
import sys
from typing import Iterable, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, ".github", "scripts"))
sys.path.insert(0, HERE)
from contracts import match_close, rt_tokens  # noqa: E402
from library import (  # noqa: E402
    BEFORE_FN,
    CLOSE,
    MOST_CHARS,
    MOST_DEPTH,
    MOST_MODULES,
    OPEN,
    angle_end,
    flat_template,
    is_name,
    over,
    read_text,
    starts_clause,
    until,
)

LIBRARY = os.path.join(ROOT, "rattle", "library")
LOCKFILE = os.path.join(HERE, "unproved.txt")
WHOLE_CRATE_REGION = "proved = False"
SKIP_DIRS = frozenset({"third_party"})
# Keywords that can precede unary `!{ ... }` / `!(...)` and are never macro names.
KEYWORDS = frozenset(
    {
        "as", "async", "await", "box", "break", "const", "continue", "crate", "else",
        "enum", "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop",
        "match", "mod", "move", "mut", "pub", "ref", "return", "self", "Self",
        "static", "struct", "super", "trait", "true", "try", "type", "unsafe", "use",
        "where", "while", "yield",
    }
)

Token = tuple[str, int]
EntryKey = tuple[str, str, str, str]  # (crate, region, file, fn_name)

HEADER = """\
# Named `fn` declarations in `rattle/library` covered by `unproved` modules or `proved = False`.
# Format (sorted by `crate | region | file | name`):
#   crate | region | file | name | count | reason
#
# A new function or higher count in an unproved region fails `unproved.py --check` until recorded here
# with a reason. Stale entries and excess counts fail too; run `python3 -B tools/contracts/unproved.py --write`
# to shrink them (it never adds entries or raises counts).
"""


@dataclass(frozen=True)
class LibraryRule:
    """Unproved settings read from a crate's `rattle_library(...)` rule."""

    crate: str
    directory: str
    proved: bool
    unproved: tuple[str, ...]


@dataclass(frozen=True)
class LockRow:
    """One row of `tools/contracts/unproved.txt`."""

    crate: str
    region: str
    file: str
    name: str
    count: int
    reason: str

    @property
    def key(self) -> EntryKey:
        return (self.crate, self.region, self.file, self.name)

    def format_line(self) -> str:
        return f"{self.crate} | {self.region} | {self.file} | {self.name} | {self.count} | {self.reason}"


@dataclass
class ParsedItem:
    """A source item relevant to discovering modules and `fn` declarations."""

    kind: str
    name: str
    line: int
    marks: frozenset[str] = frozenset()
    is_inline: bool = False
    items: list[ParsedItem] = field(default_factory=list)


# ---------------------------------------------------------------- BUILD.bazel rules


def _eval_string(node: ast.AST, path: str) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    raise ValueError(f"{path}: expected a string literal in rattle_library(...)")


def _eval_bool(node: ast.AST, path: str) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return node.value
    raise ValueError(f"{path}: expected a boolean literal for `proved` in rattle_library(...)")


def _eval_string_list(node: ast.AST, path: str) -> list[str]:
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval_string(elt, path) for elt in node.elts]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _eval_string_list(node.left, path) + _eval_string_list(node.right, path)
    raise ValueError(f"{path}: expected a list of string literals for `unproved` in rattle_library(...)")


def read_library_rules(root: str = LIBRARY) -> list[LibraryRule]:
    """Read `rattle_library(...)` rules from each production crate under `root`."""
    if not os.path.isdir(root):
        raise ValueError(f"{root}: library folder does not exist")
    rules: list[LibraryRule] = []
    for entry in sorted(os.listdir(root)):
        if entry.startswith(".") or entry in SKIP_DIRS:
            continue
        crate_dir = os.path.join(root, entry)
        build_path = os.path.join(crate_dir, "BUILD.bazel")
        if not os.path.isdir(crate_dir) or not os.path.isfile(build_path):
            continue
        tree = ast.parse(read_text(build_path), filename=build_path)
        rule_names: set[str] = {"rattle_library"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "load":
                for kw in node.keywords:
                    if kw.arg is not None and isinstance(kw.value, ast.Constant) and kw.value.value == "rattle_library":
                        rule_names.add(kw.arg)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in rule_names):
                continue
            if any(kw.arg is None for kw in node.keywords):
                raise ValueError(f"{build_path}: keyword unpacking (`**`) is not allowed in rattle_library(...)")
            kwargs = {kw.arg: kw.value for kw in node.keywords if kw.arg is not None}
            crate_name = _eval_string(kwargs["name"], build_path) if "name" in kwargs else entry
            proved = _eval_bool(kwargs["proved"], build_path) if "proved" in kwargs else True
            unproved_list = _eval_string_list(kwargs["unproved"], build_path) if "unproved" in kwargs else []
            seen: set[str] = set()
            for mod in unproved_list:
                if not mod or "|" in mod:
                    raise ValueError(f"{build_path}: invalid unproved module name {mod!r}")
                if mod in seen:
                    raise ValueError(f"{build_path}: duplicate unproved module {mod!r}")
                seen.add(mod)
            rules.append(LibraryRule(crate=crate_name, directory=crate_dir, proved=proved, unproved=tuple(unproved_list)))
    return sorted(rules, key=lambda r: r.crate)


# ---------------------------------------------------------------- Rattle source scanning


def _is_test_marked(marks: Iterable[str]) -> bool:
    return any(m == "test" or m == "cfg ( test )" for m in marks)


def _skip_fn_header(toks: Sequence[Token], i: int) -> int:
    """Return index of `{` or `;` after a `fn` signature and its contract clauses."""
    n = len(toks)
    i += 2  # past `fn` and name
    if i < n and toks[i][0] == "<":
        i = angle_end(toks, i)
    if i >= n or toks[i][0] != "(":
        return i
    i = match_close(toks, i, "(", ")") + 1
    if i + 1 < n and toks[i][0] == "-" and toks[i + 1][0] == ">":
        i = until(toks, i + 2, ("where",))
    if i < n and toks[i][0] == "where":
        i = until(toks, i + 1)
    while i < n and starts_clause(toks, i):
        while i < n and toks[i][0] != "{":
            i += 1
        if i < n and toks[i][0] == "{":
            i = match_close(toks, i, "{", "}") + 1
    return i


def _parse_body_items(toks: Sequence[Token]) -> list[ParsedItem]:
    """Find nested `fn`, `mod`, `impl`, `trait`, `extern`, or `macro_rules!` inside a function body."""
    return parse_items(toks, in_body=True)


def parse_items(toks: Sequence[Token], *, in_body: bool = False) -> list[ParsedItem]:
    """Parse items needed to walk modules and count named `fn` declarations."""
    out: list[ParsedItem] = []
    n = len(toks)
    i = 0
    marks: set[str] = set()
    while i < n:
        t, line = toks[i]
        a0 = toks[i + 1][0] if i + 1 < n else ""
        a1 = toks[i + 2][0] if i + 2 < n else ""
        a2 = toks[i + 3][0] if i + 3 < n else ""

        if t == "#" and (a0 == "[" or (a0 == "!" and a1 == "[")):
            start = i + 1 if a0 == "[" else i + 2
            end = match_close(toks, start, "[", "]")
            if a0 == "[":
                marks.add(" ".join(x for x, _ in toks[start + 1 : end]))
            i = end + 1
            continue

        if t == "pub":
            i = match_close(toks, i + 1, "(", ")") + 1 if a0 == "(" else i + 1
            continue

        if t in BEFORE_FN and (
            a0 in BEFORE_FN | {"fn", "trait", "impl"}
            or (a0[:1] == '"' and a1 in BEFORE_FN | {"fn"})
        ):
            i += 2 if a0[:1] == '"' else 1
            continue

        item: ParsedItem | None = None
        if t == "fn" and a0 and is_name(a0):
            # Avoid matching `fn(...)` function pointer types (where a0 == "(").
            body_idx = _skip_fn_header(toks, i)
            nested: list[ParsedItem] = []
            if body_idx < n and toks[body_idx][0] == "{":
                close = match_close(toks, body_idx, "{", "}")
                nested = _parse_body_items(toks[body_idx + 1 : close])
                i = close + 1
            elif body_idx < n and toks[body_idx][0] == ";":
                i = body_idx + 1
            else:
                i = body_idx
            item = ParsedItem("fn", a0, line, items=nested)
        elif t == "macro_rules" and a0 == "!" and a1 and a2 in OPEN:
            end = match_close(toks, i + 3, a2, OPEN[a2])
            macro_items: list[ParsedItem] = []
            j = i + 4
            is_template = False
            while j < end:
                after = over(toks, j) if toks[j][0] in OPEN else j + 1
                if toks[j][0] in OPEN:
                    if is_template:
                        macro_items.extend(parse_items(flat_template(toks[j + 1 : after - 1])))
                    is_template = not is_template
                j = after
            item = ParsedItem("macro", a1, line, items=macro_items)
            i = end + 1
        elif t == "use":
            end = i + 1
            while end < n and toks[end][0] != ";":
                end += 1
            marks = set()
            i = end + 1
            continue
        elif t == "ghost" and a0:
            if a0 == "{":
                i = match_close(toks, i + 1, "{", "}") + 1
            else:
                j = i + 1
                while j < n and toks[j][0] not in (";", ","):
                    j = over(toks, j) if toks[j][0] in OPEN else j + 1
                i = j + 1
            marks = set()
            continue
        elif t in ("mod", "trait", "impl", "extern") and a0:
            end = i + 1
            while end < n and toks[end][0] not in ("{", ";"):
                if toks[end][0] == "<":
                    end = angle_end(toks, end)
                elif toks[end][0] in ("(", "["):
                    end = over(toks, end)
                else:
                    end += 1
            is_inline = end < n and toks[end][0] == "{"
            if is_inline:
                close = match_close(toks, end, "{", "}")
                inner = parse_items(toks[end + 1 : close])
                item = ParsedItem(t, a0, line, is_inline=True, items=inner)
                i = close + 1
            else:
                item = ParsedItem(t, a0, line, is_inline=False)
                i = end + 1
        elif t in ("const", "static") and a0 and is_name(a0):
            end = i + 2
            while end < n and toks[end][0] != ";":
                end = over(toks, end) if toks[end][0] in OPEN else end + 1
            item_marks = frozenset(marks)
            marks = set()
            if not _is_test_marked(item_marks):
                out.extend(_parse_body_items(toks[i + 2 : end]))
            i = end + 1
            continue
        elif t in ("struct", "enum", "union", "type") and a0 and is_name(a0):
            end = i + 2
            while end < n and toks[end][0] != ";":
                has_ended = toks[end][0] == "{" and t in ("struct", "enum", "union")
                end = over(toks, end) if toks[end][0] in OPEN else end + 1
                if has_ended:
                    break
            marks = set()
            i = end if end > 0 and toks[end - 1][0] == "}" and t in ("struct", "enum", "union") else end + 1
            continue
        elif is_name(t) and t not in KEYWORDS and a0 == "!" and a1 in OPEN:
            # Skip macro invocations so macro-generated functions are counted once at definition.
            i = match_close(toks, i + 2, a1, OPEN[a1]) + 1
            marks = set()
            continue
        elif in_body and t in OPEN:
            close = match_close(toks, i, t, OPEN[t])
            out.extend(_parse_body_items(toks[i + 1 : close]))
            marks = set()
            i = close + 1
            continue
        else:
            i = over(toks, i) if t in OPEN else i + 1
            if t in OPEN or t in CLOSE or t == ";":
                marks = set()
            continue

        item.marks = frozenset(marks)
        marks = set()
        if not _is_test_marked(item.marks):
            out.append(item)
    return out


def _collect_fn_names(items: Sequence[ParsedItem], out: list[str], *, descend_mods: bool) -> None:
    """Collect all named `fn` declarations from `items`."""
    for item in items:
        if item.kind == "fn":
            out.append(item.name)
            if item.items:
                _collect_fn_names(item.items, out, descend_mods=True)
        elif item.kind in ("impl", "trait", "extern"):
            _collect_fn_names(item.items, out, descend_mods=descend_mods)
        elif item.kind == "macro":
            _collect_fn_names(item.items, out, descend_mods=True)
        elif item.kind == "mod" and item.is_inline and descend_mods:
            _collect_fn_names(item.items, out, descend_mods=True)


# ---------------------------------------------------------------- module tree walking


SOURCE_EXTS = (".rt", ".rs")


def _variant_files(base_path: str) -> list[str]:
    """Return `base_path` (if present) and any platform variants like `foo.windows.rt`, sorted."""
    ext = next((e for e in SOURCE_EXTS if base_path.endswith(e)), None)
    if ext is None:
        return [base_path] if os.path.isfile(base_path) else []
    folder = os.path.dirname(base_path)
    stem = os.path.basename(base_path)[: -len(ext)]
    if not os.path.isdir(folder):
        return []
    found: list[str] = []
    for name in sorted(os.listdir(folder)):
        if name == stem + ext or (name.startswith(stem + ".") and name.endswith(ext)):
            full = os.path.join(folder, name)
            if os.path.isfile(full):
                found.append(full)
    return found


def _child_files(item: ParsedItem, parent_file: str, folder: str) -> tuple[list[str], bool]:
    """Locate source files (including platform variants) for an external `mod foo;`, plus whether `#[path]` was used."""
    given = [m.split('"')[1] for m in item.marks if m.startswith('path = "') and m.count('"') >= 2]
    if given:
        target = os.path.normpath(os.path.join(os.path.dirname(parent_file), given[0]))
        return _variant_files(target), True
    found: list[str] = []
    for ext in SOURCE_EXTS:
        found.extend(_variant_files(os.path.join(folder, item.name + ext)))
        found.extend(_variant_files(os.path.join(folder, item.name, "mod" + ext)))
    # Deduplicate while preserving deterministic order.
    return list(dict.fromkeys(os.path.normpath(p) for p in found)), False


def _matching_region(mod_path: tuple[str, ...], regions: Sequence[tuple[str, tuple[str, ...]]]) -> str | None:
    """Return the most-specific `unproved` region covering `mod_path`, or None."""
    best: tuple[int, str] | None = None
    for region_name, prefix in regions:
        if len(mod_path) >= len(prefix) and mod_path[: len(prefix)] == prefix:
            if best is None or len(prefix) > best[0]:
                best = (len(prefix), region_name)
    return best[1] if best is not None else None


class _CrateScanner:
    """Walks one crate's module tree and counts `fn` declarations in unproved regions."""

    def __init__(self, rule: LibraryRule) -> None:
        self.rule = rule
        self.src_dir = os.path.join(rule.directory, "src")
        self.regions: list[tuple[str, tuple[str, ...]]] = [
            (entry, tuple(entry.split("-"))) for entry in rule.unproved
        ]
        self.counts: Counter[EntryKey] = Counter()
        self.matched_regions: set[str] = set()
        self.visited: set[tuple[tuple[str, ...], str]] = set()
        self.modules_seen = 0
        self.chars_read = 0

    def scan(self) -> None:
        if not self.rule.proved:
            self._scan_whole_crate()
            return
        if not self.regions:
            return
        root_files: list[str] = []
        for ext in SOURCE_EXTS:
            root_files.extend(_variant_files(os.path.join(self.src_dir, "lib" + ext)))
        for path in root_files:
            self._load_file(path, self.src_dir, ())
        unmatched = [name for name, _ in self.regions if name not in self.matched_regions]
        if unmatched:
            joined = ", ".join(unmatched)
            raise ValueError(f"{self.rule.crate}: unproved module(s) not found in src/: {joined}")

    def _read(self, path: str) -> str:
        text = str(read_text(path))
        self.chars_read += len(text)
        if self.chars_read > MOST_CHARS:
            raise ValueError(f"{self.rule.crate}: exceeded {MOST_CHARS} characters while scanning modules")
        return text

    def _rel_file(self, path: str) -> str:
        return os.path.relpath(path, self.src_dir).replace(os.sep, "/")

    def _scan_whole_crate(self) -> None:
        if not os.path.isdir(self.src_dir):
            return
        for dirpath, dirnames, filenames in os.walk(self.src_dir):
            dirnames.sort()
            for filename in sorted(filenames):
                if not filename.endswith(SOURCE_EXTS):
                    continue
                path = os.path.join(dirpath, filename)
                items = parse_items(rt_tokens(self._read(path)))
                names: list[str] = []
                _collect_fn_names(items, names, descend_mods=True)
                rel = self._rel_file(path)
                for fn_name in names:
                    self.counts[(self.rule.crate, WHOLE_CRATE_REGION, rel, fn_name)] += 1

    def _load_file(self, path: str, folder: str, mod_path: tuple[str, ...]) -> None:
        norm = os.path.normpath(path)
        visit_key = (mod_path, norm)
        if visit_key in self.visited:
            return
        self.visited.add(visit_key)
        items = parse_items(rt_tokens(self._read(norm)))
        self._walk_module(items, norm, folder, mod_path)

    def _walk_module(
        self,
        items: Sequence[ParsedItem],
        file_path: str,
        folder: str,
        mod_path: tuple[str, ...],
    ) -> None:
        self.modules_seen += 1
        if self.modules_seen > MOST_MODULES or len(mod_path) > MOST_DEPTH:
            joined = "::".join((self.rule.crate, *mod_path))
            raise ValueError(f"{joined}: more than {MOST_MODULES} modules, or modules {MOST_DEPTH} deep")

        region = _matching_region(mod_path, self.regions)
        if region is not None:
            self.matched_regions.add(region)
            names: list[str] = []
            # Inline submodules are walked recursively below so nested regions and files are handled cleanly.
            _collect_fn_names(items, names, descend_mods=False)
            rel = self._rel_file(file_path)
            for fn_name in names:
                self.counts[(self.rule.crate, region, rel, fn_name)] += 1

        for item in items:
            if item.kind != "mod":
                continue
            child_path = mod_path + (item.name,)
            child_folder = os.path.join(folder, item.name)
            if item.is_inline:
                self._walk_module(item.items, file_path, child_folder, child_path)
            else:
                child_files, has_path_attr = _child_files(item, file_path, folder)
                for child_file in child_files:
                    # Children of `foo/mod.rt` or a `#[path = "..."]` file live beside that file.
                    next_folder = (
                        os.path.dirname(child_file)
                        if has_path_attr or os.path.basename(child_file).startswith("mod.")
                        else child_folder
                    )
                    self._load_file(child_file, next_folder, child_path)


def scan_library(root: str = LIBRARY) -> dict[EntryKey, int]:
    """Count all named `fn` declarations covered by `unproved` or `proved = False` under `root`."""
    total: Counter[EntryKey] = Counter()
    for rule in read_library_rules(root):
        scanner = _CrateScanner(rule)
        scanner.scan()
        total.update(scanner.counts)
    return dict(sorted(total.items()))


# ---------------------------------------------------------------- lockfile reading, checking and shrinking


def parse_lockfile_text(text: str, path: str = LOCKFILE) -> tuple[list[LockRow], list[str]]:
    """Parse lockfile text into `(rows, errors)` without mutating or silently dropping bad lines."""
    rows: list[LockRow] = []
    errors: list[str] = []
    seen_keys: set[EntryKey] = set()
    prev_key: EntryKey | None = None

    for lineno, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = [p.strip() for p in raw.split("|")]
        if len(parts) != 6:
            errors.append(f"{path}:{lineno}: expected 6 `|`-separated fields: {raw!r}")
            continue
        crate, region, rel_file, name, count_str, reason = parts
        if not crate or not region or not rel_file or not name:
            errors.append(f"{path}:{lineno}: empty crate, region, file, or function name")
            continue
        try:
            count = int(count_str)
        except ValueError:
            errors.append(f"{path}:{lineno}: count must be a positive integer, got {count_str!r}")
            continue
        if count <= 0 or str(count) != count_str:
            errors.append(f"{path}:{lineno}: count must be a positive integer, got {count_str!r}")
            continue
        if not reason:
            errors.append(f"{path}:{lineno}: missing reason for `{crate} | {region} | {rel_file} | {name}`")
            continue
        row = LockRow(crate=crate, region=region, file=rel_file, name=name, count=count, reason=reason)
        if row.key in seen_keys:
            errors.append(f"{path}:{lineno}: duplicate entry `{crate} | {region} | {rel_file} | {name}`")
            continue
        if prev_key is not None and row.key < prev_key:
            errors.append(
                f"{path}:{lineno}: lockfile is not sorted: `{crate} | {region} | {rel_file} | {name}` "
                f"comes after `{prev_key[0]} | {prev_key[1]} | {prev_key[2]} | {prev_key[3]}`"
            )
        seen_keys.add(row.key)
        prev_key = row.key
        rows.append(row)

    return rows, errors


def read_lockfile(path: str = LOCKFILE) -> tuple[list[LockRow], list[str]] | None:
    """Read `path`, or return None if it does not exist."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return parse_lockfile_text(f.read(), path)


def compare(actual: dict[EntryKey, int], listed: Sequence[LockRow]) -> tuple[list[str], list[str]]:
    """Return `(growth_errors, shrink_errors)` comparing `actual` source counts against `listed` rows."""
    known: dict[EntryKey, LockRow] = {row.key: row for row in listed}
    growth: list[str] = []
    shrink: list[str] = []

    for key, count in sorted(actual.items()):
        crate, region, rel_file, name = key
        row = known.get(key)
        if row is None:
            example = f"{crate} | {region} | {rel_file} | {name} | {count} | <REASON>"
            growth.append(
                f"rattle/library/{crate}/src/{rel_file}: unrecorded function `{name}` (count {count}) "
                f"in unproved region `{region}`; prove it, or record it in tools/contracts/unproved.txt "
                f"with a reason: `{example}`"
            )
        elif count > row.count:
            growth.append(
                f"rattle/library/{crate}/src/{rel_file}: `{name}` in unproved region `{region}` grew "
                f"from {row.count} to {count}; prove the addition, or update its count and reason in "
                f"tools/contracts/unproved.txt"
            )

    for row in listed:
        current = actual.get(row.key, 0)
        if current == 0:
            shrink.append(
                f"stale lockfile entry `{row.crate} | {row.region} | {row.file} | {row.name}` "
                f"(no longer present in source); run `python3 -B tools/contracts/unproved.py --write`"
            )
        elif current < row.count:
            shrink.append(
                f"excess count in lockfile for `{row.crate} | {row.region} | {row.file} | {row.name}` "
                f"(lockfile has {row.count}, source has {current}); run "
                f"`python3 -B tools/contracts/unproved.py --write`"
            )

    return growth, shrink


def shrink_rows(actual: dict[EntryKey, int], listed: Sequence[LockRow]) -> list[LockRow]:
    """Shrink `listed` against `actual`: drops stale entries and lowers excess counts, never adding or raising."""
    kept: list[LockRow] = []
    for row in sorted(listed, key=lambda r: r.key):
        current = actual.get(row.key, 0)
        if current <= 0:
            continue
        new_count = min(row.count, current)
        kept.append(
            LockRow(
                crate=row.crate,
                region=row.region,
                file=row.file,
                name=row.name,
                count=new_count,
                reason=row.reason,
            )
        )
    return kept


def format_lockfile(rows: Sequence[LockRow]) -> str:
    return HEADER + "".join(row.format_line() + "\n" for row in sorted(rows, key=lambda r: r.key))


def write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def summary_text(actual: dict[EntryKey, int]) -> str:
    by_region: Counter[tuple[str, str]] = Counter()
    for (crate, region, _, _), count in actual.items():
        by_region[(crate, region)] += count
    lines = [f"{'crate':<8} {'region':<34} {'fns':>5}"]
    for (crate, region), count in sorted(by_region.items()):
        lines.append(f"{crate:<8} {region:<34} {count:>5}")
    lines.append(f"{'total':<8} {'':<34} {sum(actual.values()):>5}")
    return "\n".join(lines)


def main(argv: Sequence[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=LIBRARY, help="the folder of the library's crates")
    ap.add_argument("--lockfile", default=LOCKFILE, help="path to unproved.txt")
    ap.add_argument("--list", action="store_true", help="list each counted unproved function")
    ap.add_argument("--check", action="store_true", help="fail on any drift from the lockfile")
    ap.add_argument("--write", action="store_true", help="shrink the lockfile (never adds entries or raises counts)")
    args = ap.parse_args(argv)

    try:
        actual = scan_library(args.root)
    except ValueError as err:
        print(f"error: {err}")
        return 1

    if args.write:
        loaded = read_lockfile(args.lockfile)
        if loaded is None:
            print(f"error: {args.lockfile} does not exist; `--write` can only shrink an existing lockfile")
            return 1
        rows, parse_errors = loaded
        if parse_errors:
            for parse_err in parse_errors:
                print(f"error: {parse_err}")
            return 1
        shrunk = shrink_rows(actual, rows)
        write_text(args.lockfile, format_lockfile(shrunk))
        growth, _ = compare(actual, shrunk)
        for msg in growth:
            print(msg)
        if growth:
            print(
                f"shrank {args.lockfile} to {sum(r.count for r in shrunk)} function(s), "
                f"but {len(growth)} unrecorded growth item(s) remain and must be added manually with a reason"
            )
            return 1
        print(f"wrote {args.lockfile}: {len(shrunk)} entries ({sum(r.count for r in shrunk)} functions)")
        return 0

    if args.check:
        loaded = read_lockfile(args.lockfile)
        if loaded is None:
            print(f"error: {args.lockfile} does not exist")
            return 1
        rows, parse_errors = loaded
        if parse_errors:
            for parse_err in parse_errors:
                print(f"error: {parse_err}")
            return 1
        growth, shrink = compare(actual, rows)
        for msg in growth + shrink:
            print(msg)
        total_fns = sum(actual.values())
        print(
            f"{len(actual)} unproved function entries ({total_fns} declarations), "
            f"{len(growth)} new/grown, {len(shrink)} stale/excess"
        )
        return 1 if (growth or shrink) else 0

    if args.list:
        for (crate, region, rel_file, name), count in sorted(actual.items()):
            print(f"{crate} | {region} | {rel_file} | {name} | {count}")
        return 0

    print(summary_text(actual))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
