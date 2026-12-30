# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `strength`: how it reads a function, what it writes into the copy, and above all which
answers it takes from the compiler. The compiler is a stand-in (`_Strength.check_crate`, the step that
proves the helpers), so no compiler package is needed. A last layer runs the real one, over the twenty
contracts of tests/fixtures/strength (ten lax, ten that fix their result), and only when
$RATTLE_COMPILER names a compiler package that has a `prove/` folder.

The rules that these tests keep: `loose` needs a caller and two twins that are proved; `fixed` needs a
run in which the planted lax contract was refused; and a helper that the compiler did not check is
never counted as proved.

Run: python3 -m unittest discover -s tests -p test_strength.py -v
"""

import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import cargo_rattle

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent / "cargo-rattle"
CASES = HERE / "fixtures" / "strength"

SOURCE = '''#![targets("x86_64-linux")]

#[derive(Drop)]
pub struct Pair { pub low: u32, high: u32 }

// strength: loose: a bound is all that callers need
/// Says little.
#[total]
pub fn bound(a: u32) -> u32
    ensures {
        result ≤ a -- a comment } with a brace
    }
{
    a / 2
}

impl<T: Drop + Copy> Stack<T> {
    pub fn top(&self) -> Option<T>
    { None }

    pub(crate) fn hidden(&self) {}
}

impl Drop for Pair {
    fn drop(&mut self) {}
}

mod inner {
    pub unsafe fn raw(p: *const u8) -> u8 { *p }
}

#[cfg(test)]
pub fn only_in_tests() {}

fn private(a: u32) -> u32 { a }
'''


def read_one(source, name):
    functions, _ = cargo_rattle._st_functions(source, Path("lib.rt"))
    return next(f for f in functions if f.name == name)


class Reading(unittest.TestCase):
    def test_the_public_functions_and_no_others(self):
        functions, skipped = cargo_rattle._st_functions(SOURCE, Path("lib.rt"))
        self.assertEqual([(f.title, f.prefix) for f in functions],
                         [("bound", ""), ("Stack::top", "impl-Stack-T-"), ("raw", "inner-")])
        self.assertEqual(skipped, 1)  # `drop` of the trait impl
        self.assertEqual(functions[2].unsupported, "it is `unsafe`")

    def test_the_contract_the_marks_and_the_reason(self):
        f = read_one(SOURCE, "bound")
        self.assertEqual([word for word, _ in f.clauses], ["ensures"])
        self.assertEqual(f.marks, ["total"])
        self.assertEqual(f.reason, "a bound is all that callers need")
        self.assertEqual(f.params, [("a", "u32", "own")])
        self.assertEqual(f.returns, "u32")

    def test_a_mark_without_a_reason_marks_nothing(self):
        self.assertIsNone(read_one("// strength: loose:\npub fn f() -> u32 { 1 }\n", "f").reason)

    def test_parameters(self):
        param = cargo_rattle._st_param
        self.assertEqual(param("&mut self"), ("self", "Self", "mut"))
        self.assertEqual(param("v: &mut Vec<u32>"), ("v", "Vec<u32>", "mut"))
        self.assertEqual(param("mut x: &'a [u8]"), ("x", "[u8]", "ref"))
        self.assertIsNone(param("(a, b): (u32, u32)"))

    def test_the_name_that_the_compiler_gives_a_method(self):
        functions, _ = cargo_rattle._st_functions("mod g { impl<'a, C: X> Gcm<'a, C> { pub fn f(&self) {} } }",
                                                  Path("lib.rt"))
        self.assertEqual(functions[0].prefix, "g-impl-Gcm-C-")

    def test_a_later_block_of_a_type_has_its_number(self):
        source = ("impl S { pub fn a(&self) {} }\nimpl T { pub fn b(&self) {} }\nimpl S { pub fn c(&self) {} }\n"
                  "mod m { impl S { pub fn d(&self) {} } }\nimpl S { pub fn e(&self) {} }")
        functions, _ = cargo_rattle._st_functions(source, Path("lib.rt"))
        self.assertEqual([f.prefix for f in functions],
                         ["impl-S-", "impl-T-", "impl-S-2-", "m-impl-S-", "impl-S-3-"])

    def test_the_structs(self):
        self.assertEqual(cargo_rattle._st_structs(SOURCE), {"Pair": [("low", "u32"), ("high", "u32")]})


class RawNames(unittest.TestCase):
    def test_a_block_with_a_raw_name_is_read(self):
        functions, _ = cargo_rattle._st_functions("mod r#loop { pub fn f(x: u8) -> u8 { x } }", Path("lib.rt"))
        self.assertEqual([f.name for f in functions], ["f"])


class Values(unittest.TestCase):
    def setUp(self):
        self.types = cargo_rattle._StTypes({"Pair": [("low", "u32"), ("high", "u32")]}, [7])

    def test_values_stay_in_their_type(self):
        self.assertEqual(self.types.values("u8"), [0, 1, 2, 7, 6, 8, 255])
        self.assertIn(-128, self.types.values("i8"))
        self.assertNotIn(-1, self.types.values("u64"))
        self.assertEqual(self.types.values("bool"), [False, True])
        with self.assertRaises(cargo_rattle._StNoValues):
            self.types.values("f64")

    def test_result_payloads_use_only_numbers_that_fit_the_arm(self):
        types = cargo_rattle._StTypes({}, [1, 250, 300])
        values = types.values("Result<i8, u8>")
        self.assertIn(("Err", 250), values)
        self.assertNotIn(("Ok", 250), values)
        self.assertNotIn(("Err", 300), values)
        self.assertEqual(types.values("i8")[:3], [0, 1, -1])
        self.assertIn(("Err", True), types.values("Result<i8, bool>"))

    def test_the_numbers_that_a_contract_is_tried_with(self):
        source = """pub const LIMIT: u8 = 73;
const MOST: usize = 0x1_0;
const NAME: &str = "7";
const TWICE: u8 = 2 * 73;
const MASK: u8 = 0x_f_;
// const LIMIT: u8 = 17;
/* const LIMIT: u8 = 29; */
const EXAMPLE: &str = r#"const LIMIT: u8 = 37;"#;
mod nested { pub const SIZE: usize = super::MOST; }
// const SIZE: usize = super::LIMIT;
pub fn f(x: u32) -> u8
    requires { x ≢ 1_000 }
    requires { x < 0x1_00 }
    requires { x ≡ types.LIMIT }
    ensures { result ≡ 1 }
{ 1 }
"""
        [f], _ = cargo_rattle._st_functions(source, Path("lib.rt"))
        constants, aliases = {}, {}
        cargo_rattle._st_constants(source, cargo_rattle._st_read(source), constants, aliases)
        self.assertEqual(constants, {"LIMIT": 73, "MOST": 16, "MASK": 15})
        self.assertEqual(aliases, {"SIZE": "MOST"})
        types = cargo_rattle._StTypes({}, [], constants).for_function(f)
        self.assertEqual(types.numbers, [1000, 256, 73, 1])
        self.assertIn((73,), types.product([types.values("u32")], most=60))

    def test_the_numbers_come_before_their_neighbours(self):
        types = cargo_rattle._StTypes({}, [10, 20, 30, 40, 50, 60])
        self.assertEqual(types.values("u8"), [0, 1, 2, 10, 20, 30, 40, 50, 60, 9])

    def test_bounded_search_matches_the_ranked_product(self):
        for lengths in ((), (2, 0), (1,), (2, 1, 4, 3, 1), (3, 2, 3, 3, 3), (7, 1, 2)):
            domains = [range(n) for n in lengths]
            ranked = sorted(itertools.product(*(d[:10] for d in domains)),
                            key=lambda t: (max(t, default=0), sum(t), t))
            for limit in (0, 1, 12, 60, 200):
                with self.subTest(lengths=lengths, limit=limit):
                    self.assertEqual(self.types.product(domains, limit), ranked[:limit])

    def test_each_argument_can_supply_the_only_nonzero_value(self):
        domains = [range(6)] * 32
        choices = self.types.product(domains, most=33)
        self.assertEqual(choices, [(0,) * 32] + [(0,) * i + (1,) + (0,) * (31 - i) for i in reversed(range(32))])

    def test_code_and_facts(self):
        types = self.types
        self.assertEqual(types.code("i32", -3), "-3i32")
        self.assertEqual(types.code("Vec<u32>", []), "Vec::new()")
        self.assertIn("list.push(1u32);", types.code("Vec<u32>", [1]))
        pair = types.values("Pair")[0]
        self.assertEqual(types.code("Pair", pair), "Pair { low: 0u32, high: 0u32 }")
        self.assertEqual(types.facts("p.now", "Pair", pair), [("p.now.low", "0"), ("p.now.high", "0")])
        self.assertEqual(types.facts("a", "i32", -3), [("a", "(pos 0 -ℤ pos 3)")])
        self.assertEqual(types.facts("x.now", "[u32]", [1, 2]), [("x.now", "(1 ∷ 2 ∷ [])")])

    def test_result_inputs_pin_the_variant_and_its_payload(self):
        facts = self.types.facts
        self.assertEqual(facts("x.old", "Result<u8, i16>", ("Err", 1)), [("x.old", "(Err (pos 1))")])
        self.assertEqual(facts("x", "Option<Result<u8, bool>>", ("Some", ("Ok", 2))), [("x", "(Some (Ok (2)))")])
        self.assertEqual(facts("x", "Result<u8, ()>", ("Err", ())), [("x", "(Err (tt))")])
        with self.assertRaises(cargo_rattle._StNoValues):
            facts("x", "Result<Pair, u8>", ("Ok", self.types.values("Pair")[0]))

    def test_nested_arrays_and_array_slices(self):
        types = self.types
        self.assertEqual(cargo_rattle._st_bracket("[[i32; 2]; 3]"), ("[i32; 2]", "3"))
        self.assertEqual(cargo_rattle._st_bracket("[[i32; 2]]"), ("[i32; 2]", None))
        self.assertIsNone(cargo_rattle._st_bracket("[u8][u8]"))
        self.assertIsNone(cargo_rattle._st_bracket("[]"))

        grid_vals = types.values("[[u8; 2]; 2]")
        self.assertEqual(grid_vals[0], [[0, 0], [0, 0]])
        self.assertEqual(types.code("[[u8; 2]; 2]", [[1, 2], [3, 4]]), "[[1u8, 2u8], [3u8, 4u8]]")
        self.assertEqual(types.facts("g", "[[u8; 2]; 2]", [[1, 2], [3, 4]]),
                         [("g", "((1 ∷ 2 ∷ []) ∷ (3 ∷ 4 ∷ []) ∷ [])")])
        self.assertEqual(types.term("&[[i32; 2]; 1]", [[-1, 2]]),
                         "(((pos 0 -ℤ pos 1) ∷ pos 2 ∷ []) ∷ [])")

        slice_vals = types.values("&[[u8; 2]]")
        self.assertIn([], slice_vals)
        self.assertIn([[0, 0]], slice_vals)
        self.assertEqual(types.code("&[[u8; 2]]", [[1, 2]]), "[[1u8, 2u8]]")
        self.assertEqual(types.facts("s.now", "&[[u8; 2]]", [[1, 2]]),
                         [("s.now", "((1 ∷ 2 ∷ []) ∷ [])")])

        with self.assertRaises(cargo_rattle._StNoValues):
            types.values("[[u8; 2]; 100]")
        with self.assertRaises(cargo_rattle._StNoValues):
            types.term("UnknownType", 0)
        with self.assertRaises(cargo_rattle._StNoValues):
            types.facts("x", "UnknownType", 0)
        with self.assertRaises(cargo_rattle._StNoValues):
            types.term("[(u8, [u16; 2]); 2]", [(0, [1, 2]), (3, [4, 5])])
        with self.assertRaises(cargo_rattle._StNoValues):
            types.code("UnknownType", 0)

    def test_a_clause_that_is_false_drops_a_candidate_and_an_unknown_one_does_not(self):
        f = read_one("pub fn f(a: u32) -> u32\n    requires { a < 3 }\n    ensures { specs.odd result } { a }", "f")
        self.assertTrue(cargo_rattle._st_hopeless(f, "requires", {"a": 5}))
        self.assertFalse(cargo_rattle._st_hopeless(f, "requires", {"a": 1}))
        self.assertFalse(cargo_rattle._st_hopeless(f, "ensures", {"a": 1, "result": 2}))


class Helpers(unittest.TestCase):
    def helpers(self, source, name="f"):
        f = read_one(source, name)
        return cargo_rattle._StHelpers(f, cargo_rattle._StTypes({}, []))

    def test_two_calls_with_their_own_copies(self):
        text = self.helpers("pub fn f(a: u32, v: &mut u32, s: &[u8]) -> u32\n    requires { a < v.old }\n"
                            "    ensures { v.new ≡ a } { a }").twice("d")
        self.assertIn("a__2: u32, v: &mut u32, v__2: &mut u32, s: &[u8]", text)
        self.assertIn("requires { a__2 ≡ a }", text)
        self.assertIn("requires { v__2.old ≡ v.old }", text)
        self.assertIn("ensures { v.new ≡ v__2.new }", text)
        self.assertIn("requires { a < v.old }", text)
        self.assertIn("f(a, v, s);", text)
        self.assertIn("f(a__2, v__2, s);", text)
        self.assertIn("prove! { strength_r1 ≡ strength_r2 };", text)
        self.assertNotIn("ensures { v.new ≡ a }", text)  # a helper gets nothing from the callee but by the call

    def test_array_slice_helpers_emit_valid_types_and_assignments(self):
        h = self.helpers("pub fn f(rows: &mut [[u8; 2]]) -> u8\n    ensures { result ≤ 255 } { 0 }")
        caller = h.inputs("c0", ([[1, 2]],))
        self.assertIn("let mut a0 = [[1u8, 2u8]];", caller)
        self.assertNotIn("let mut a0: [[u8; 2]]", caller)
        twin = h.twin("t0", ([[1, 2]],), (0, ([[3, 4]],)))
        self.assertIn("rows[0] = [3u8, 4u8];", twin)
        self.assertIn("requires { rows.old ≡ ((1 ∷ 2 ∷ []) ∷ []) }", twin)
        apart = h.apart("a0", (0, ([[1, 2]],)), (0, ([[3, 4]],)))
        self.assertIn("-> ([[u8; 2]; 1], [[u8; 2]; 1])", apart)

    def test_a_twin_has_the_contract_the_inputs_and_another_body(self):
        source = "pub fn f(a: u32) -> u32\n    requires { a < 3 }\n    ensures { a ≤ result } { a }"
        twin = self.helpers(source).twin("w", (2,), (9, ()))
        for line in ("requires { a < 3 }", "requires { a ≡ 2 }", "ensures { a ≤ result }", "    9u32"):
            self.assertIn(line, twin)
        caller = self.helpers(source).inputs("i", (2,))
        self.assertNotIn("requires", caller)  # a caller with no precondition proves the callee's at these values
        self.assertIn("let a0: u32 = 2u32;", caller)


def fake_checker(refused=(), broken=None, status=None, extra="", shown=100, unchecked=()):
    """A `check_crate` that answers with the text that the compiler would print. It reads which helpers were
    asked for from `only`, refuses those whose name has one of `refused` in it, and for `broken` (a name)
    says once that the compiler has no such function. It prints only the first `shown` errors, as the
    compiler does, and refuses every helper with a planted false claim (`..._c`) but those in `unchecked`."""
    asked = []

    def check(self, name, theorem, only=()):
        asked.append(list(only))
        if broken and broken in only:
            return 1, "error: no function `%s` to prove\n\nfound 1 error\n" % broken
        hit = [helper for helper in only if any(word in helper for word in refused)
               or helper.endswith("_c") and helper.rsplit("-", 1)[-1] not in unchecked]
        text = "".join("error: `%s` has goals that its tactic doesn't prove\n  --> src/lib.rt:1:1\n\n" % helper
                       for helper in hit[:shown]) + extra
        count = len(hit) + extra.count("error:")
        if count:
            text += "found %d errors\n" % count
        return (status if status is not None else 1 if text else 0), text

    check.asked = asked
    return check


def job_for(source):
    """A `_Strength` with one crate whose root holds `source`, and no compiler."""
    job = cargo_rattle._Strength.__new__(cargo_rattle._Strength)
    root = Path(tempfile.mkdtemp()) / "lib.rt"
    root.write_bytes(source.encode("utf-8"))
    job.pristine = {("c", root): source}
    crate = mock.Mock(root=root)
    job.items = {"c": {"crate": crate}}
    job.unsnapped = []
    return job, root


LAX = "#![targets(\"x86_64-linux\")]\n\npub fn f(a: u32) -> u32\n    ensures { a ≤ result }\n{\n    a\n}\n"


class Verdicts(unittest.TestCase):
    """Which answers of the compiler count, through `_st_one_crate` with the stand-in."""

    def ask(self, checker, source=LAX):
        job, root = job_for(source)
        self.addCleanup(shutil.rmtree, root.parent, True)
        functions, _ = cargo_rattle._st_functions(source, root)
        for n, f in enumerate(functions):
            f.number = n
        with mock.patch.object(cargo_rattle._Strength, "check_crate", checker):
            return cargo_rattle._st_one_crate(job, "c", functions, cargo_rattle._StTypes({}, []))

    CANARY = "strength_canary_det"

    def test_each_contract_is_tried_with_its_own_numbers(self):
        source = """#![targets("x86_64-linux")]
pub fn codes(x: u8) -> u8
    ensures { x < 10 → x < 20 → x < 30 → x < 40 → x < 50 → x < 60 → result ≡ 0 }
{ 0 }
pub fn first(x: u8) -> u8
    requires { x ≡ 73 }
    ensures { 40 ≤ result }
    ensures { result ≤ 41 }
{ 40 }
pub fn second(x: u8) -> u8
    requires { x ≡ 90 }
    ensures { result ≤ 1 }
{ 0 }
"""
        with self.subTest("a counterexample"):
            found = {v.f.name: v for v in self.ask(fake_checker(refused=("_det", "_no")), source)}
            self.assertEqual({n: (v.verdict, v.witness and v.witness[0]) for n, v in found.items() if n != "codes"},
                             {"first": ("loose", (73,)), "second": ("loose", (90,))})
        with self.subTest("an input for `fixed`"):
            found = {v.f.name: v.verdict for v in self.ask(fake_checker(refused=("canary_det", "_no")), source)}
            self.assertEqual(found, {"codes": "fixed", "first": "fixed", "second": "fixed"})

    def test_a_refused_det_without_a_checked_counterexample_is_open(self):
        [v] = self.ask(fake_checker(refused=(self.CANARY, "_det", "_no", "_w")))
        self.assertEqual((v.verdict, v.witness), ("open", None))

    def test_loose_needs_the_caller_and_two_twins(self):
        [v] = self.ask(fake_checker(refused=(self.CANARY, "_det", "_no")))
        self.assertEqual(v.verdict, "loose")
        self.assertNotEqual(v.witness[1], v.witness[2])
        [v] = self.ask(fake_checker(refused=(self.CANARY, "_det", "_no", "_in")))
        self.assertEqual(v.verdict, "open")

    def test_one_proved_twin_is_no_counterexample(self):
        def refused_but_the_first_twin(self, name, theorem, only=()):
            text = "".join("error: `%s` has goals that its tactic doesn't prove\n  --> src/lib.rt:1:1\n\n" % h
                           for h in only if h == "strength_canary_det" or h.endswith(("_det", "_no"))
                           or "_w" in h and not h.endswith("_0"))
            return (1 if text else 0), text + "found %d errors\n" % text.count("error:")
        [v] = self.ask(refused_but_the_first_twin)
        self.assertEqual(v.verdict, "open")

    def test_an_input_with_private_fields_is_no_counterexample(self):
        source = "pub struct S { x: u32 }\nimpl S {\n    pub fn f(&self) -> u32 { 1 }\n}\n"
        job, root = job_for(source)
        self.addCleanup(shutil.rmtree, root.parent, True)
        [f], _ = cargo_rattle._st_functions(source, root)
        closed = set()
        structs = cargo_rattle._st_structs(source, closed=closed)
        self.assertEqual(closed, {"S"})
        for hidden, wanted in ((closed, "open"), ((), "loose")):
            types = cargo_rattle._StTypes(structs, [], closed=hidden)
            with mock.patch.object(cargo_rattle._Strength, "check_crate", fake_checker(refused=(self.CANARY, "_det", "_no"))):
                [v] = cargo_rattle._st_one_crate(job, "c", [f], types)
            self.assertEqual(v.verdict, wanted, v.why)

    def test_fixed_is_a_proved_det(self):
        [v] = self.ask(fake_checker(refused=(self.CANARY, "_no")))
        self.assertEqual(v.verdict, "fixed")

    def test_a_contract_that_proves_false_is_not_fixed(self):
        [v] = self.ask(fake_checker(refused=(self.CANARY,)))
        self.assertEqual(v.verdict, "open")
        self.assertIn("False", v.why)

    def test_a_run_that_accepts_the_planted_lax_contract_says_nothing(self):
        with self.assertRaisesRegex(cargo_rattle.Refused, "planted lax contract"):
            self.ask(fake_checker(refused=("_no",)))

    def test_a_helper_that_the_compiler_does_not_have_is_not_proved(self):
        [v] = self.ask(fake_checker(refused=(self.CANARY, "_no"), broken="strength_0_det"))
        self.assertEqual(v.verdict, "open")
        self.assertIn("is refused", v.why)

    def test_without_the_check_for_contradiction_nothing_is_fixed(self):
        [v] = self.ask(fake_checker(refused=(self.CANARY,), broken="strength_0_no"))
        self.assertEqual(v.verdict, "open")
        self.assertIn("contradictory", v.why)

    def test_an_error_that_belongs_to_no_helper_refuses_the_run(self):
        with self.assertRaisesRegex(cargo_rattle.Refused, "refuses the package"):
            self.ask(fake_checker(extra="error: something else\n\n", status=1))

    def test_the_helpers_are_asked_for_by_their_whole_names_and_the_copy_is_put_back(self):
        source = "mod m {\n    impl P {\n        pub fn f(&self) -> u32 { 1 }\n    }\n}\n"
        checker = fake_checker(refused=(self.CANARY, "_no"))
        self.ask(checker, source)
        self.assertIn("m-impl-P-strength_0_det", checker.asked[0])


class Hidden(unittest.TestCase):
    """The compiler prints only the first errors of many, and may leave a helper unchecked."""
    CANARY = "strength_canary_det"
    MANY = "".join("pub fn f%d(a: u32) -> u32 { a }\n" % n for n in range(12))

    def test_what_is_not_printed_is_not_proved(self):
        checker = fake_checker(refused=(self.CANARY, "_det", "_no", "_w", "_in"), shown=3)
        verdicts = Verdicts.ask(self, checker, self.MANY)
        self.assertEqual([v.verdict for v in verdicts], ["open"] * 12)

    def test_hidden_twins_give_no_counterexample(self):
        checker = fake_checker(refused=(self.CANARY, "_det", "_no", "_w"), shown=3)
        self.assertEqual({v.verdict for v in Verdicts.ask(self, checker, self.MANY)}, {"open"})

    def test_a_cut_list_is_asked_again_in_portions(self):
        source = "".join("pub fn f%d(a: u32) -> u32 { a }\n" % n for n in range(60))
        checker = fake_checker(refused=(self.CANARY, "_det", "_no"))
        self.assertEqual({v.verdict for v in Verdicts.ask(self, checker, source)}, {"loose"})
        self.assertIn(cargo_rattle._ST_PORTION + 1, map(len, checker.asked))  # a portion and the planted one

    def test_an_answer_needs_a_run_of_its_own_that_succeeds(self):
        usual = fake_checker(refused=(self.CANARY, "_no"))

        def fails_alone(job, name, theorem, only=()):
            status, text = usual(job, name, theorem, only)
            return (status, text) if "strength_canary_det" in only or any(h.endswith("_c") for h in only) else (1, "")

        [v] = Verdicts.ask(self, fails_alone)
        self.assertEqual(v.verdict, "open")
        self.assertIn("doesn't succeed", v.why)

    def test_an_answer_needs_its_control_refused(self):
        [v] = Verdicts.ask(self, fake_checker(refused=(self.CANARY, "_no"), unchecked=("strength_0_det_c",)))
        self.assertEqual(v.verdict, "open")
        for name in ("strength_0_in0_c", "strength_0_w0_0_c"):
            [v] = Verdicts.ask(self, fake_checker(refused=(self.CANARY, "_det", "_no"), unchecked=(name,)))
            self.assertEqual(v.verdict, "open", name)

    def test_the_control_claims_false(self):
        name, _, _, source, full = cargo_rattle._st_control(
            ("strength_1_det", None, 0, "pub fn strength_1_det(a: u32)\n{\n    a;\n}\n", "m-strength_1_det"))
        self.assertEqual((name, full), ("strength_1_det_c", "m-strength_1_det_c"))
        self.assertIn("fn strength_1_det_c(a: u32)\n{\n    prove! { ⊥ };", source)


class Made(unittest.TestCase):
    """Values of a type with private fields come from its constructors."""
    SOURCE = ("pub struct C { n: u32 }\nimpl C {\n    #[total]\n    pub fn new(start: u32) -> C\n"
              "        ensures { result.n ≡ start }\n    { C { n: start } }\n"
              "    pub fn get(&self) -> u32\n        ensures { result ≤ self.now.n } { 0 }\n}\n")

    def test_the_value_is_the_call_and_the_twin_has_what_the_constructor_says(self):
        functions, _ = cargo_rattle._st_functions(self.SOURCE, Path("lib.rt"))
        types = cargo_rattle._StTypes({"C": [("n", "u32")]}, [], closed={"C"},
                                      ctors=cargo_rattle._st_constructors(functions))
        value = types.values("C")[1]
        self.assertEqual(types.code("C", value), "C::new(1u32)")
        twin = cargo_rattle._StHelpers(functions[1], types).twin("w", (value,), (1, ()))
        self.assertIn("self.now.n ≡ (1)", twin)
        self.assertNotIn("result.n", twin)

    def test_a_constructor_that_may_not_end_or_says_nothing_is_none(self):
        for source in ("impl C { pub fn new() -> C\n    ensures { result.n ≡ 0 } { x } }",
                       "impl C { #[total]\n    pub fn new() -> C { x } }"):
            functions, _ = cargo_rattle._st_functions(source, Path("lib.rt"))
            self.assertEqual(cargo_rattle._st_constructors(functions), {}, source)

    def test_results_and_enums(self):
        types = cargo_rattle._StTypes({}, [], enums=cargo_rattle._st_enums("enum E { A, B }\nenum F { C(u32) }\nenum G { D, H(u8) }"))
        self.assertEqual(types.enums, {"E": ["A", "B"], "G": ["D"]})
        values = types.values("Result<u32, E>")
        self.assertEqual(types.code("Result<u32, E>", values[0]), "Ok(0u32)")
        self.assertEqual(types.code("Result<u32, E>", values[-1]), "Err(E::B)")


class Enums(unittest.TestCase):
    def test_a_crate_reads_its_own_enum_and_no_name_with_two_meanings(self):
        others = {}
        merge = cargo_rattle._st_merge_enums
        self.assertEqual(merge(others, {"Error": ["Long"], "Kind": ["A"]}), {"Error": ["Long"], "Kind": ["A"]})
        self.assertEqual(merge(others, {"Error": ["Other"]}), {"Error": ["Other"], "Kind": ["A"]})
        self.assertEqual(merge(others, {}), {"Kind": ["A"]})


class TrialProof(unittest.TestCase):
    def test_a_compiler_that_asks_for_then_typing_gets_it_and_no_other_does(self):
        """Preview 4 refuses a library's theorem without it; preview 2 doesn't know the word."""
        for asks in (True, False):
            job = object.__new__(cargo_rattle._Strength)
            crate = types.SimpleNamespace(kind="lib", root="lib.rt")
            job.items = {"c": {"crate": crate, "pc": types.SimpleNamespace(contracts="c.rtk", theorem="c.rth"),
                               "library": []}}
            job.groups = lambda crate: ([], [], [])
            job.feature_flags = job.common = job.contract_words = lambda *a: []
            job.interface_words = job.antt_words = lambda *a, **k: []
            seen = []

            def step(words):
                seen.append(words)
                if asks and words[0] == "theorem" and "--then-typing" not in words:
                    return 1, "", "error: ... and give this step `--then-typing` to say so"
                return 0, "", ""

            job.step = step
            self.assertEqual(job.check_crate("c", True), (0, ""))
            self.assertEqual([("--then-typing" in w) for w in seen],
                             [False, False, True] if asks else [False, False])


class NotCompared(unittest.TestCase):
    """What a helper's equality says nothing of."""

    def why(self, source, name="f"):
        defs, models = cargo_rattle._st_definitions(source)
        f = read_one(source, name)
        return f.unsupported or cargo_rattle._StTypes({}, [], defs=defs, models=models).not_compared(f)

    def test_state_that_a_call_can_change(self):
        for source in (
                "pub fn f(o: Option<&mut u32>) -> u32 { 0 }",
                "pub struct S<'a> { to: &'a mut u32 }\npub fn f(s: S<'_>) -> u32 { 0 }",
                "pub type S<'a> = &'a mut u32;\npub fn f(s: S<'_>) -> u32 { 0 }",
                "pub struct S(Cell<u32>);\nimpl S { pub fn f(&self) -> u32 { 0 } }",
                "pub fn f(c: &std::cell::Cell<u32>) -> u32 { 0 }",
                "pub fn f(p: *mut u32) -> u32 { 0 }",
                "pub fn f(a: &AtomicU32) -> u32 { 0 }",
                "pub fn f(it: IterMut<u32>) -> u32 { 0 }",
                "pub fn f(w: Writer<'_>) -> u32 { 0 }",
                "pub struct S { on: Box<dyn Watch + Drop> }\npub fn f(s: &S) -> u32 { 0 }",
                "pub fn f<F: FnMut() + Drop>(g: F) -> u32 { 0 }",
                "pub fn f() -> u32\n    ensures io { length io.new ≡ 1 } { 0 }",
                "pub fn f() -> u32\n    always { x } { 0 }",
                "pub fn f(a: u32) -> u32\n    ghost limit: { ℕ }\n    ensures { a ≤ result } { a }",
                "pub struct B { x: u32 }\nimpl Model for B { ghost Value = { ℕ }; }\npub fn f() -> B { 0 }",
                "pub struct B { x: u32 }\nimpl Model for B { ghost Value = { ℕ }; }\npub fn f(b: &mut B) { }"):
            self.assertIsNotNone(self.why(source), source)

    def test_plain_values(self):
        for source in (
                "pub fn f(a: u32, v: &mut Vec<u32>, s: &[u8]) -> u32 { 0 }",
                "pub struct P { x: u32 }\nimpl P { pub fn f(&mut self) -> u32 { 0 } }",
                "pub struct B { x: u32 }\nimpl Model for B { ghost Value = { ℕ }; }\npub fn f(b: &B) -> u32 { 0 }",
                "pub struct Shared { x: u32 }\npub fn f(s: &Shared) -> u32 { 0 }"):
            self.assertIsNone(self.why(source), source)

    def test_names_of_the_source_that_the_helpers_must_not_take(self):
        text = Helpers.helpers(self, "pub fn f(open: u32, r1: &u32) -> u32 { open }").twice("d")
        self.assertIn("requires { open__2 ≡ «open» }", text)
        self.assertIn("let strength_r1 = f(open, r1);", text)


class Command(unittest.TestCase):
    def test_the_help_names_the_three_answers(self):
        out = subprocess.run([sys.executable, str(TOOL), "strength", "--help"], capture_output=True, text=True,
                             encoding="utf-8").stdout
        for word in ("fixed", "loose", "open"):
            self.assertIn(word, out)


def real_compiler():
    named = os.environ.get("RATTLE_COMPILER")
    if not named or sys.platform == "win32":
        return None
    folder = Path(named) if Path(named).is_dir() else Path(named).parent
    return named if (folder / "prove" / "KIT.json").is_file() else None


@unittest.skipUnless(real_compiler(), "no compiler package with a proof kit in $RATTLE_COMPILER")
class RealCompiler(unittest.TestCase):
    def test_loose_only_on_a_particular_result_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / "src").mkdir()
            shutil.copy(CASES / "Rattle.json", package)
            shutil.copytree(CASES / "proofs", package / "proofs")
            (package / "src/lib.rt").write_text('''#![targets("x86_64-linux")]

#[total]
pub fn missing_error(status: Result<u8, i16>) -> u8
    requires { status ≡ Err (pos 1) }
    ensures { result ≤ 1 }
{ 0 }

#[total]
pub fn missing_ok(status: &Result<u8, u8>) -> u8
    requires { status.now ≡ Ok 2 }
    ensures { result ≤ 1 }
{ 1 }

#[total]
pub fn accept(status: Result<u8, u8>) -> u8
    requires { status ≡ Ok 73 }
    ensures { result ≤ 1 }
{ 0 }

#[total]
pub fn retry(status: &Result<u8, i16>) -> u8
    requires { status.now ≡ Err (pos 90) }
    ensures { result ≤ 1 }
{ 1 }

#[total]
pub fn ack(status: Result<(), u8>) -> u8
    requires { status ≡ Ok tt }
    ensures { result ≤ 1 }
{ 0 }

#[total]
pub fn fixed(status: Result<u8, u8>) -> u8
    requires { status ≡ Ok 1 }
    ensures { result ≡ 1 }
{ 1 }

#[total]
pub fn impossible(status: Result<u8, u8>) -> u8
    requires { status ≡ Err 1 }
    requires { status ≡ Ok 1 }
    ensures { result ≤ 1 }
{ 0 }
''', encoding="utf-8")
            run = subprocess.run([sys.executable, str(TOOL), "strength", "--message-format", "json", "--deny-loose",
                                  "--compiler", real_compiler()], cwd=package, capture_output=True, text=True,
                                 encoding="utf-8", timeout=1800, check=False)
            self.assertEqual(run.returncode, 101, run.stderr)
            found = {e["function"]: e for e in map(json.loads, run.stdout.splitlines())}
            self.assertEqual({f: e["verdict"] for f, e in found.items()},
                             {"missing_error": "loose", "missing_ok": "loose", "ack": "loose",
                              "accept": "loose", "retry": "loose", "fixed": "fixed", "impossible": "open"}, found)
            for name, status in (("missing_error", "Err(1)"), ("missing_ok", "Ok(2)"), ("ack", "Ok(())"),
                                 ("accept", "Ok(73)"), ("retry", "Err(90)")):
                w = found[name]["witness"]
                self.assertEqual(w["inputs"], "status = " + status)
                self.assertEqual({w["first"], w["second"]}, {"result = 0", "result = 1"})
            self.assertIsNone(found["impossible"]["witness"])

    def test_an_unrelated_contract_cannot_crowd_out_the_only_legal_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / "src").mkdir()
            shutil.copy(CASES / "Rattle.json", package)
            shutil.copytree(CASES / "proofs", package / "proofs")
            (package / "src/lib.rt").write_text('''#![targets("x86_64-linux")]

#[total]
pub fn codes() -> [u8; 6]
    ensures { result ≡ [ 10, 20, 30, 40, 50, 60 ] }
{ [10, 20, 30, 40, 50, 60] }

#[total]
pub fn first(status: Option<u8>) -> u8
    requires { status ≡ Some 73 }
    ensures { result ≤ 1 }
{ 0 }

#[total]
pub fn second(status: Option<u8>) -> u8
    requires { status ≡ Some 90 }
    ensures { result ≤ 1 }
{ 1 }

#[total]
pub fn exact(x: u8) -> u8
    requires { x ≡ 86 }
    ensures { result ≡ x }
{ x }

#[total]
pub fn impossible(x: u8) -> u8
    requires { x ≡ 86 }
    requires { x ≡ 87 }
    ensures { result ≡ x }
{ x }
''', encoding="utf-8")
            run = subprocess.run([sys.executable, str(TOOL), "strength", "--deny-loose", "--message-format", "json",
                                  "--compiler", real_compiler(), "--function", "first", "--function", "second",
                                  "--function", "exact", "--function", "impossible"], cwd=package, capture_output=True,
                                 text=True, encoding="utf-8", timeout=1800)
            self.assertEqual(run.returncode, 101, run.stderr or run.stdout)
            found = {e["function"]: e for e in map(json.loads, run.stdout.splitlines())}
            self.assertEqual({f: e["verdict"] for f, e in found.items()},
                             {"first": "loose", "second": "loose", "exact": "fixed", "impossible": "open"}, found)
            for name, n in (("first", 73), ("second", 90)):
                w = found[name]["witness"]
                self.assertEqual(w["inputs"], "status = Some(%d)" % n)
                self.assertEqual({w["first"], w["second"]}, {"result = 0", "result = 1"})
            self.assertIsNone(found["impossible"]["witness"])

    def test_a_mutable_slice_can_change_contents_but_not_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / "src").mkdir()
            shutil.copy(CASES / "Rattle.json", package)
            shutil.copytree(CASES / "proofs", package / "proofs")
            (package / "src" / "lib.rt").write_text('''#![targets("x86_64-linux")]

#[total]
pub fn size_only(items: &mut [u8])
    requires { length items.old ≡ 2 }
    ensures { length items.new ≡ length items.old }
{ }

#[total]
pub fn both(a: &mut [u8], b: &mut [u16])
    requires { length a.old ≡ 0 }
    ensures { a.new ≡ a.old }
    ensures { length b.new ≡ length b.old }
{ }

#[total]
pub fn unchanged(items: &mut [u8])
    ensures { items.new ≡ items.old }
{ }

#[total]
pub fn empty(items: &mut [u8])
    requires { length items.old ≡ 0 }
    ensures { length items.new ≡ length items.old }
{ }

#[total]
pub fn array(items: &mut [u8; 2])
    ensures { length items.new ≡ length items.old }
{ }
''', encoding="utf-8")
            run = subprocess.run([sys.executable, str(TOOL), "strength", "--message-format", "json", "--deny-loose",
                                  "--compiler", real_compiler()], cwd=package, capture_output=True, text=True,
                                 encoding="utf-8", timeout=1800)
            self.assertEqual(run.returncode, 101, run.stderr)
            found = {e["function"]: e for e in map(json.loads, run.stdout.splitlines())}
            self.assertEqual({k: v["verdict"] for k, v in found.items()},
                             {"size_only": "loose", "both": "loose", "unchanged": "fixed",
                              "empty": "fixed", "array": "loose"}, found)
            for name in ("size_only", "both"):
                w = found[name]["witness"]
                self.assertNotEqual(w["first"], w["second"])
                if name == "both":
                    self.assertIn("a = []", w["inputs"])
                    for key in ("first", "second"):
                        self.assertIn("a becomes []", w[key])
                else:
                    for key in ("first", "second"):
                        self.assertRegex(w[key], r"^items becomes \[\d+, \d+\]$")

    def test_examples_need_proofs_in_both_directions_at_the_same_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / "src").mkdir()
            shutil.copy(CASES / "Rattle.json", package)
            shutil.copytree(CASES / "proofs", package / "proofs")
            (package / "src/lib.rt").write_text('''#![targets("x86_64-linux")]

#[total]
pub fn window(x: u8) -> u8
    requires { x ≡ 5 }
    ensures { x ≤ result }
    ensures { result ≤ 7 }
{ x }

#[total]
pub fn either() -> u8
    ensures { result ≤ 1 }
{ 0 }

#[total]
pub fn any(x: u8) -> u8
    ensures { result ≤ 255 }
{ x }

#[total]
pub fn exact(x: u8) -> u8
    requires { x ≡ 2 }
    ensures { result ≡ x }
{ x }

#[total]
pub fn empty_at_zero(x: u8) -> u8
    ensures { x ≡ 1 }
    ensures { result ≡ 2 }
{ 2 }

#[total]
pub fn answer() -> u8
    ensures { result ≡ 42 }
{ 42 }

#[total]
pub fn impossible(x: u8) -> u8
    requires { x ≡ 0 }
    requires { x ≡ 1 }
    ensures { result ≡ x }
{ x }
''', encoding="utf-8")
            run = subprocess.run([sys.executable, str(TOOL), "strength", "--examples", "--message-format", "json",
                                  "--deny-loose", "--compiler", real_compiler()], cwd=package, capture_output=True,
                                 text=True, encoding="utf-8", timeout=1800, check=False)
            self.assertEqual(run.returncode, 101, run.stderr)
            found = {e["function"]: e for e in map(json.loads, run.stdout.splitlines())}
            window = found["window"]["examples"]
            self.assertEqual(window["inputs"], "x = 5")
            self.assertCountEqual(window["allowed"], [5, 6, 7])
            self.assertNotIn(window["excluded"], [None, 5, 6, 7])
            self.assertCountEqual(found["either"]["examples"]["allowed"], [0, 1])
            self.assertIsNone(found["any"]["examples"]["excluded"])
            self.assertEqual(found["exact"]["verdict"], "fixed")
            exact = found["exact"]["examples"]
            self.assertEqual((exact["inputs"], exact["allowed"]), ("x = 2", [2]))
            self.assertNotIn(exact["excluded"], [None, 2])
            self.assertEqual(found["empty_at_zero"]["examples"], {"inputs": "x = 0", "allowed": [], "excluded": None})
            self.assertEqual(found["answer"]["examples"]["allowed"], [42])
            self.assertEqual(found["impossible"]["verdict"], "open")
            self.assertIsNone(found["impossible"]["examples"])

    def test_more_lax_contracts_than_the_compiler_prints_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "cases"
            shutil.copytree(CASES, package)
            (package / "src" / "stray.rt").write_text("".join(
                "#[total]\npub fn many_%d(a: u32) -> u32\n    ensures { a ≤ result }\n{\n    a\n}\n" % n
                for n in range(130)), encoding="utf-8", newline="\n")
            root = package / "src" / "lib.rt"
            root.write_text(root.read_text(encoding="utf-8").replace("pub mod limits;", "pub mod limits;\npub mod stray;"),
                            encoding="utf-8", newline="\n")
            run = subprocess.run([sys.executable, str(TOOL), "strength", "--message-format", "json",
                                  "--compiler", real_compiler()], cwd=package, capture_output=True, text=True,
                                 encoding="utf-8", timeout=1800)
            self.assertEqual(run.returncode, 0, run.stderr)
            many = [e for e in map(json.loads, run.stdout.splitlines()) if e["function"].startswith("many_")]
            self.assertEqual([e["verdict"] for e in many], ["loose"] * 130)

    def test_reachable_first_and_seventh_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / "src").mkdir()
            shutil.copyfile(CASES / "Rattle.json", package / "Rattle.json")
            shutil.copytree(CASES / "proofs", package / "proofs")
            (package / "src/lib.rt").write_text("""#![targets("x86_64-linux")]

#[total]
pub fn first(a: u8, b: u8, c: u8, d: u8, e: u8, f: u8) -> u8
    requires { a ≡ 1 }
    requires { b ≤ 7 }
    ensures { result ≡ a }
{ a }

#[total]
pub fn seventh(a: u8, b: u8, c: u8, d: u8, e: u8, f: u8, g: u8) -> u8
    requires { g ≡ 1 }
    ensures { result ≤ g }
{ g }

#[total]
pub fn impossible(a: u8, b: u8, c: u8, d: u8, e: u8, f: u8, g: u8) -> u8
    requires { g ≡ 1 }
    requires { g ≡ 0 }
    ensures { result ≡ g }
{ g }
""", encoding="utf-8", newline="\n")
            run = subprocess.run([sys.executable, str(TOOL), "strength", "--message-format", "json",
                                  "--compiler", real_compiler()], cwd=package, capture_output=True, text=True,
                                 encoding="utf-8", timeout=1800)
            self.assertEqual(run.returncode, 0, run.stderr)
            found = {e["function"]: e for e in map(json.loads, run.stdout.splitlines())}
            self.assertEqual({f: e["verdict"] for f, e in found.items()},
                             {"first": "fixed", "seventh": "loose", "impossible": "open"})
            self.assertIsNone(found["impossible"]["witness"])

    def test_ten_lax_and_ten_fixed_contracts(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "cases"
            shutil.copytree(CASES, package)
            before = sorted((p.relative_to(package).as_posix(), p.read_bytes())
                            for p in package.rglob("*") if p.is_file())
            run = subprocess.run([sys.executable, str(TOOL), "strength", "--message-format", "json",
                                  "--compiler", real_compiler()], cwd=package, capture_output=True, text=True,
                                 encoding="utf-8", timeout=1800)
            self.assertEqual(run.returncode, 0, run.stderr)
            found = {e["function"]: e for e in map(json.loads, run.stdout.splitlines())}
            for name, entry in found.items():
                short = name.split("::")[-1]
                wanted = {"lax": "loose", "fix": "fixed"}.get(short[:3])
                if wanted:
                    self.assertEqual(entry["verdict"], wanted, (name, entry))
            self.assertEqual(sum(n.split("::")[-1].startswith("lax_") for n in found), 10)
            self.assertEqual(sum(n.split("::")[-1].startswith("fixed_") for n in found), 10)
            self.assertEqual(found["odd_contradiction"]["verdict"], "open")
            self.assertEqual(found["odd_on_purpose"]["on_purpose"], "the caller only needs a bound")
            self.assertFalse(found["odd_partial"]["total"])
            for name, entry in found.items():
                if name.startswith("carried_"):
                    self.assertEqual(entry["verdict"], "open", (name, entry))
            self.assertEqual(sum(n.startswith("carried_") for n in found), 7)
            self.assertEqual(found["Counter::made_lax"]["verdict"], "loose", found["Counter::made_lax"])
            self.assertIn("Counter::new(", found["Counter::made_lax"]["witness"]["inputs"])
            self.assertEqual(found["Counter::made_fixed"]["verdict"], "fixed", found["Counter::made_fixed"])
            after = sorted((p.relative_to(package).as_posix(), p.read_bytes())
                           for p in package.rglob("*") if p.is_file())
            self.assertEqual(before, after, "strength changed the package")

    def test_constructor_calls_are_not_necessarily_different_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / "src").mkdir()
            shutil.copy(CASES / "Rattle.json", package)
            shutil.copytree(CASES / "proofs", package / "proofs")
            (package / "src" / "lib.rt").write_text('''#![targets("x86_64-linux")]

#[derive(Drop)]
pub struct Id { n: u8 }

impl Id {
    #[total]
    pub fn new(tag: u8) -> Id
        ensures { result.n ≡ cond (eqb tag 2) 1 0 }
    {
        Id { n: if tag == 2 { 1 } else { 0 } }
    }
}

#[total]
pub fn choose() -> Id
    ensures { result.n ≤ 1 }
{
    Id::new(0)
}

#[derive(Drop)]
pub struct Zero { n: u8 }

impl Zero {
    #[total]
    pub fn new(_tag: u8) -> Zero
        ensures { result.n ≡ 0 }
    {
        Zero { n: 0 }
    }
}

#[total]
pub fn reset(out: &mut Zero)
    ensures { out.new.n ≤ 1 }
{
    *out = Zero::new(0);
}

#[total]
pub fn padded() -> (u8, Zero)
    ensures { (result.0 ≡ 0) × (result.1.n ≤ 1) }
{
    (0, Zero::new(0))
}
''', encoding="utf-8")
            run = subprocess.run([sys.executable, str(TOOL), "strength", "--message-format", "json",
                                  "--compiler", real_compiler()], cwd=package, capture_output=True, text=True,
                                 encoding="utf-8", timeout=1800)
            self.assertEqual(run.returncode, 0, run.stderr)
            found = {e["function"]: e for e in map(json.loads, run.stdout.splitlines())}
            for name in ("reset", "padded"):
                self.assertEqual(found[name]["verdict"], "open", found[name])
                self.assertIsNone(found[name]["witness"])
            choice = found["choose"]
            self.assertEqual(choice["verdict"], "loose", choice)
            pair = {choice["witness"][side] for side in ("first", "second")}
            self.assertIn("result = Id::new(2)", pair)
            self.assertTrue(pair & {"result = Id::new(0)", "result = Id::new(1)"}, pair)

    def test_nested_fixed_arrays_and_array_slices_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / "src").mkdir()
            shutil.copy(CASES / "Rattle.json", package)
            shutil.copytree(CASES / "proofs", package / "proofs")
            (package / "src" / "lib.rt").write_text('''#![targets("x86_64-linux")]

#[total]
pub fn grid_lax(w: &[[i32; 2]; 2]) -> u32
    ensures { result ≤ 1 }
{
    if w[0][0] >= 0 { 1 } else { 0 }
}

#[total]
pub fn grid_fixed(w: &[[i32; 2]; 2]) -> u32
    ensures { result ≡ 4 }
{
    let _ = w[0][0];
    4
}

#[total]
pub fn slice_of_arrays_lax(rows: &[[u8; 2]]) -> u8
    ensures { result ≤ 255 }
{
    if rows.len() > 0 { rows[0][0] } else { 0 }
}
''', encoding="utf-8")
            run = subprocess.run([sys.executable, str(TOOL), "strength", "--message-format", "json",
                                  "--compiler", real_compiler()], cwd=package, capture_output=True, text=True,
                                 encoding="utf-8", timeout=1800)
            self.assertEqual(run.returncode, 0, run.stderr)
            found = {e["function"]: e for e in map(json.loads, run.stdout.splitlines())}
            self.assertEqual(found["grid_lax"]["verdict"], "loose", found["grid_lax"])
            self.assertEqual(found["grid_fixed"]["verdict"], "fixed", found["grid_fixed"])
            self.assertEqual(found["slice_of_arrays_lax"]["verdict"], "loose", found["slice_of_arrays_lax"])


if __name__ == "__main__":
    unittest.main()
