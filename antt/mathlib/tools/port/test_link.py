# SPDX-License-Identifier: Apache-2.0
"""Run in this folder: python -m unittest test_link"""
import time
import unittest

from link import BINDS


class Binds(unittest.TestCase):
    def bound(self, text):
        return [m[m.lastindex] for m in BINDS.finditer(text)]

    def test_left_side_of_a_clause(self):
        self.assertEqual(self.bound("f {x = y} {a {b = c}} n = n\n"), ["{x = y} {a {b = c}} n"])

    def test_braces_are_read_in_one_way(self):
        start = time.perf_counter()
        self.bound("! {{" + "}}{{" * 16)
        self.assertLess(time.perf_counter() - start, 1)


if __name__ == "__main__":
    unittest.main()
