# SPDX-License-Identifier: Apache-2.0
"""Run in this folder: python -m unittest test_check"""
import os
import sys
import unittest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Statements(unittest.TestCase):
    def test_a_label_names_one_file_in_the_folder(self):
        from check import file_name

        for label in ("../escaped", "/etc/passwd", "a/b", "a\0b"):
            name = file_name(label)
            self.assertEqual(os.path.basename(name), name)
            self.assertNotIn("\0", name)
        self.assertNotEqual(file_name("a/b"), file_name("a%2Fb"))
        self.assertEqual(file_name("Nat.succ_le"), "Nat.succ_le.txt")


if __name__ == "__main__":
    unittest.main()
