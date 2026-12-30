# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Each planted bug of controls.py still finds its place. The rows run only for a change to the workflows or tools/ci,
so a change to another tool could else leave a row behind that fails a later pull request of somebody else."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import controls  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class Rows(unittest.TestCase):
    def test_the_text_of_each_planted_bug_occurs_once(self):
        stale = []
        for rel, old, *_ in controls.CONTROLS:
            path = ROOT / rel
            count = path.read_text(encoding="utf-8").count(old) if path.is_file() else 0
            if count != 1:
                stale.append((rel, count, old))
        self.assertEqual(stale, [], "repair these rows of tools/ci/controls.py together with the change")


if __name__ == "__main__":
    unittest.main()
