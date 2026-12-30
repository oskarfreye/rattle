# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of std_methods.py: no compiler and no rustdoc needed, the inputs are made here."""
import json
import tempfile
import unittest
from pathlib import Path

import std_methods


def function(id_: int, name: str, stable: bool = True) -> dict:
    level = {"stable": {"since": "1.0.0"}} if stable else "unstable"
    return {"name": name, "visibility": "public", "stability": {"feature": "f", "level": level}, "inner": {"function": {}}}


def rustdoc(directory: Path, crate: str, impls: dict) -> None:
    """`impls` is {type name: [(method, stable)]} for inherent impls, or {(type, trait): [method]} for a trait's."""
    index, paths, next_id = {}, {}, 100
    for key, methods in impls.items():
        type_name, trait = key if isinstance(key, tuple) else (key, None)
        type_id, impl_id = next_id, next_id + 1
        next_id += 2
        paths[str(type_id)] = {"path": ["alloc", "m", type_name]}
        items = []
        for method in methods:
            name, stable = method if isinstance(method, tuple) else (method, True)
            index[str(next_id)] = function(next_id, name, stable)
            items.append(next_id)
            next_id += 1
        index[str(impl_id)] = {
            "crate_id": 0,
            "inner": {"impl": {
                "trait": {"path": trait, "id": 1} if trait else None,
                "for": {"resolved_path": {"path": type_name, "id": type_id}},
                "items": items,
            }},
        }
    (directory / f"{crate}.json").write_text(json.dumps({"index": index, "paths": paths}), encoding="utf-8")


def contracts(directory: Path, crate: str, rows: list) -> None:
    lines = []
    for type_name, name, trait in rows:
        lines.append(json.dumps({
            "reason": "function", "name": name, "test_only": False, "visibility": "pub", "exported": True,
            "owner": {"kind": "impl", "type": f"std::m::{type_name}<T>", "trait": trait},
        }))
    (directory / f"{crate}.contracts").write_text("\n".join(lines) + "\n", encoding="utf-8")


class Compare(unittest.TestCase):
    def rows(self, theirs: dict, ours: list) -> list[str]:
        with tempfile.TemporaryDirectory() as root:
            docs, mine = Path(root, "docs"), Path(root, "mine")
            docs.mkdir()
            mine.mkdir()
            rustdoc(docs, "core", theirs)
            rustdoc(docs, "alloc", {})
            rustdoc(docs, "std", {})
            contracts(mine, "core", ours)
            contracts(mine, "alloc", [])
            contracts(mine, "std", [])
            return std_methods.compare(docs, mine)[0]

    def test_what_each_side_lacks(self):
        rows = self.rows({"Vec": ["push", "as_mut_str"]}, [("Vec", "push", None), ("Vec", "try_push", None)])
        self.assertEqual(rows, ["A Vec as_mut_str", "B Vec try_push"])

    def test_an_unstable_method_of_rust_is_not_asked_about(self):
        self.assertEqual(self.rows({"Vec": [("push", True), ("push_within", False)]}, [("Vec", "push", None)]), [])

    def test_a_method_that_ours_has_as_a_trait_s_makes_no_line(self):
        self.assertEqual(self.rows({"Vec": ["len"]}, [("Vec", "len", "core::Len")]), [])

    def test_a_method_that_rust_has_only_in_a_trait_is_a_t_line(self):
        rows = self.rows({("Box", "AsRef"): ["as_ref"], "Box": ["new"]}, [("Box", "new", None), ("Box", "as_ref", None)])
        self.assertEqual(rows, ["T Box as_ref AsRef"])

    def test_a_type_that_only_one_side_has_makes_no_line(self):
        self.assertEqual(self.rows({"Vec": ["push"]}, [("Other", "push", None)]), [])


class Written(unittest.TestCase):
    def check(self, rows: list[str]) -> int:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "std_methods.rt")
            path.write_text(std_methods.render(rows, "rustc test"), encoding="utf-8")
            return std_methods.check(path)

    def test_a_good_file_passes(self):
        self.assertEqual(self.check(["A Vec foo", "B Vec bar", "T Box as_ref AsRef"]), 0)

    def test_an_unsorted_file_fails(self):
        self.assertEqual(self.check(["B Vec bar", "A Vec foo"]), 1)

    def test_a_repeat_fails(self):
        self.assertEqual(self.check(["A Vec foo", "A Vec foo"]), 1)

    def test_a_malformed_line_fails(self):
        self.assertEqual(self.check(["A Vec"]), 1)


if __name__ == "__main__":
    unittest.main()
