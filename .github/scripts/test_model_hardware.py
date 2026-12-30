"""model_hardware.py: a model passes only when the processor agrees with it and every planted error is found."""
import re
import tempfile
import unittest
from pathlib import Path

import model_hardware as m

SEEN = m.X86_PLANTS[0][3]


class Judge(unittest.TestCase):
    CLEAN = (0, "4609 forms compared in 147488 runs; 0 differ, 0 did not run")
    FOUND = (1, "DIFFERS  baseline ShiftImm Sar [49c1ff01] in 1 of 32, first at input 0: flags")

    def judge(self, clean, planted, seen=SEEN):
        return m.judge("x86", clean, planted, seen)

    def test_agreement_and_a_found_error_pass(self):
        self.assertEqual(self.judge(self.CLEAN, self.FOUND), [])

    def test_a_difference_fails(self):
        self.assertIn("differs from this processor", self.judge(self.FOUND, self.FOUND)[0])

    def test_an_error_that_is_not_found_fails(self):
        self.assertIn("did not find", self.judge(self.CLEAN, self.CLEAN)[0])

    def test_an_error_found_in_the_wrong_place_fails(self):
        self.assertIn("did not find", self.judge(self.CLEAN, (1, "DIFFERS  baseline Mov S32 [8bc6] in 1 of 32"))[0])

    def test_a_comparison_that_crashes_finds_nothing(self):
        self.assertIn("did not find", self.judge(self.CLEAN, (134, self.FOUND[1]))[0])

    def test_a_vector_shift_is_not_a_shift_of_integers(self):
        self.assertIsNone(SEEN.search("DIFFERS  optimizing ShiftLanes Shl W32 [c5f172f101]"))


class Portions(unittest.TestCase):
    def test_a_portion_keeps_line_numbers_and_leaves_out_the_rest(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = Path(folder) / "a.tsv", Path(folder) / "b.tsv"
            first.write_text("a\t00\tcompare\nb\t01\tcompare\n", encoding="utf-8")
            second.write_text("c\t02\tcompare\nd\t03\tit has no bytes\n", encoding="utf-8")
            work = Path(folder) / "out"
            work.mkdir()
            lines = m.portion([first, second], work, (1, 2)).read_text(encoding="utf-8").split("\n")
            self.assertEqual([line.split("\t")[2] for line in lines[:4]],
                             ["outside the portion 1/2", "compare", "outside the portion 1/2", "it has no bytes"])

    def test_no_portion_is_the_whole_list(self):
        with tempfile.TemporaryDirectory() as folder:
            first = Path(folder) / "a.tsv"
            first.write_text("a\t00\tcompare\n", encoding="utf-8")
            self.assertEqual(m.portion([first], Path(folder), None).read_text(encoding="utf-8"), "a\t00\tcompare\n")


@unittest.skipUnless((m.ROOT / "x86-model/x86-compare").exists(), "ci_controls.py runs a copy of .github/ alone")
class Sources(unittest.TestCase):
    def test_every_plant_finds_its_line_once(self):
        for file, old, new, _ in m.X86_PLANTS:
            text = (m.ROOT / file).read_text(encoding="utf-8")
            self.assertNotEqual(m.plant(text, old, new), text, file)


@unittest.skipUnless((m.FORMS / "routines.tsv").exists(), "ci_controls.py runs a copy of .github/ alone")
class Routines(unittest.TestCase):
    """routines.tsv has the instructions of routines that are written as bytes, so it must say what they say."""

    rows = None

    @classmethod
    def setUpClass(cls):
        cls.rows = [line.split("\t") for line in (m.FORMS / "routines.tsv").read_text(encoding="utf-8").split("\n") if line]

    def test_each_row_has_a_name_bytes_and_a_reason_or_compare(self):
        for row in self.rows:
            self.assertEqual(len(row), 3, row)
            self.assertRegex(row[1], r"^([0-9a-f]{2}){1,15}$")

    def test_the_overflow_routine_has_these_instructions(self):
        source = (m.ROOT / "rattle/compiler/backend/runtime/src/overflow.rt").read_text(encoding="utf-8")
        body = source[source.index("pub fn reporting"):]
        blob = "".join(f"{int(byte, 16):02x}" for byte in re.findall(r"0x([0-9a-f]{2})", body))
        for name, code, _ in self.rows:
            if name.startswith("routine overflow"):
                self.assertIn(code, blob, name)

    def test_the_stubs_are_what_push_far_load_writes(self):
        # object/src/stubs.rt: push_far_load(r), then `jmp rax` for a near field.
        for name, code, _ in self.rows:
            parts = name.split()
            if parts[:2] == ["routine", "stub"] and parts[2] == "lea" and "rip" in name:
                register = parts[3].rstrip(",")
                number = {"rax": 0, "rsi": 6, "r8": 8, "r15": 15}[register]
                high, low = divmod(number, 8)
                self.assertEqual(code, "%02x8d%02x00000000" % (0x48 + high * 4, low * 8 + 5))


if __name__ == "__main__":
    unittest.main()
