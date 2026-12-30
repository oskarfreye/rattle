# SPDX-License-Identifier: Apache-2.0
"""Run in this folder: python -m unittest test_full"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.dirname(HERE))
from no_links import refuse_links  # noqa: E402


@unittest.skipIf(os.name == "nt", "full.sh and its links need a Unix system")
class Full(unittest.TestCase):
    def test_a_linked_set_is_not_written_into(self):
        with tempfile.TemporaryDirectory() as d:
            work, outside = os.path.join(d, "work"), os.path.join(d, "outside")
            os.makedirs(os.path.join(work, "old"))
            for side in "ve":
                os.makedirs(os.path.join(outside, side))
                os.symlink(os.path.join(outside, side), os.path.join(work, "old", side))
            open(os.path.join(work, "old", "meta.json"), "w").close()
            ran = subprocess.run(
                ["bash", os.path.join(HERE, "full.sh"), work, "old", "run", "true"],
                capture_output=True,
            )
            self.assertNotEqual(ran.returncode, 0)
            self.assertEqual(os.listdir(os.path.join(outside, "v")), [])


@unittest.skipIf(os.name == "nt", "links need a Unix system")
class NoLinks(unittest.TestCase):
    def test_a_workspace_with_a_link_stops_the_program(self):
        with tempfile.TemporaryDirectory() as d:
            work = os.path.join(d, "work")
            os.makedirs(os.path.join(work, "set"))
            refuse_links(work)
            for name, target in (("set/way-run.json", "file"), ("out", "folder")):
                os.symlink(os.path.join(d, target), os.path.join(work, name))
                with self.assertRaises(SystemExit):
                    refuse_links(work)
                os.remove(os.path.join(work, name))


class Plant(unittest.TestCase):
    def test_a_folder_that_is_a_path_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "src"), os.path.join(d, "a", "b")
            os.makedirs(src)
            parts = [{}, {"sub": ["x", 0, 0, "t"]}]
            meta = [{"fid": n, "folder": "../escaped", "form": "c", "decl": " = zero", "parts": parts} for n in range(3)]
            with open(os.path.join(src, "meta.json"), "w", encoding="utf8") as f:
                json.dump(meta, f)
            with open(os.path.join(src, "fam-run.tsv"), "w", encoding="utf8") as f:
                f.writelines(f"{n}\t\t\tadmitted\t-\t-\n" for n in range(3))
            ran = subprocess.run([sys.executable, os.path.join(HERE, "plant.py"), src, "run", dst], capture_output=True, text=True)
            self.assertIn("is no name of a folder", ran.stderr)
            self.assertEqual(os.listdir(d), ["src"])


if __name__ == "__main__":
    unittest.main()
