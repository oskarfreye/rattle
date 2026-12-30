"""Each crate of stack/ has a Rattle.json, so that `cargo rattle add --path` can use it. It names the crates that
test.sh names, and in `packages` all that those need in turn."""
import json
import pathlib
import re
import unittest

STACK = pathlib.Path(__file__).resolve().parent


class Manifests(unittest.TestCase):
    def test_each_manifest_agrees_with_test_sh(self):
        text = (STACK / "test.sh").read_text(encoding="utf-8")
        block = text[text.index("CRATES=("):]
        crates = {name: (folder, [d for d in deps.split(",") if d]) for folder, name, deps in
                  re.findall(r'"([^":]+):([^":]+):([^"]*)"', block[:block.index("\n)")])}
        for name, (folder, deps) in crates.items():
            with self.subTest(folder):
                manifest = json.loads((STACK / folder / "Rattle.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["name"], name)
                self.assertEqual(manifest["crates"], {name: {"path": ".", "deps": ["std"] + deps}})
                every, todo = set(), list(deps)
                while todo:
                    other = todo.pop()
                    if other not in every:
                        every.add(other)
                        todo += crates[other][1]
                self.assertEqual(set(manifest.get("packages", {})), every)
                for other, entry in manifest.get("packages", {}).items():
                    self.assertEqual(entry["path"], "../" + crates[other][0])
                    theirs = json.loads((STACK / crates[other][0] / "Rattle.json").read_text(encoding="utf-8"))
                    self.assertEqual(entry["version"], theirs["version"])


if __name__ == "__main__":
    unittest.main()
