#!/usr/bin/env python3
"""Compare the model of a processor with the processor this runs on, one instruction at a time.

    python3 -B .github/scripts/model_hardware.py x86      # on x86-64 Linux with AVX2, FMA and BMI2

A C program runs each instruction from many states and writes down the states after it. A Lean program
then runs the model from the same states. For the model this checks:

  1. the comparison finds no difference, and every instruction it should have was there;
  2. after one wrong rule is planted in the model, the comparison of the same recording finds it, in
     the instructions that have the rule. Every plant of the model is tried on its own.

The changed file is put back. It needs cc and lake, and leaves its recording in the folder --work, if
that is given. --portion K/N compares the forms whose line number leaves K modulo N, which every kind
of instruction has some of, so a long comparison can go in parts. x86-model/x86-compare says what is
not compared.

Another processor (ARM64, for one) goes in as a second entry of MODELS: the machines it runs on, a
function that records and gives (folder, program, arguments), and its plants.
"""
from __future__ import annotations

import argparse
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CC = ["cc", "-O2", "-Wall", "-Wextra", "-Werror"]


FORMS = ROOT / "rattle/compiler/backend/x86/tests/forms/src"


def portion(forms, work, which):
    """The list of the forms for the recorder and the comparer: forms.tsv, which the Rattle crate beside
    it writes, and routines.tsv, the instructions that the compiler's hand-assembled routines have and
    that no backend's encoder writes. With a portion, the lines outside it say so; line numbers stay."""
    text = "".join(path.read_text(encoding="utf-8").rstrip("\n") + "\n" for path in forms)
    out = []
    for number, line in enumerate(text.split("\n")):
        parts = line.split("\t")
        if which and len(parts) == 3 and parts[2] == "compare" and number % which[1] != which[0]:
            parts[2] = f"outside the portion {which[0]}/{which[1]}"
        out.append("\t".join(parts))
    path = work / "forms.tsv"
    path.write_text("\n".join(out), encoding="utf-8", newline="\n")
    return path


def x86(work, inputs, which):
    here = ROOT / "x86-model/x86-compare"
    forms = portion([FORMS / "forms.tsv", FORMS / "routines.tsv"], work, which)
    run([*CC, "-o", work / "record", here / "record.c"])
    run([work / "record", forms, str(inputs or 32), work / "records"])
    return here, "x86-compare", [forms, work / "records"]


SHIFTS = re.compile(r"^DIFFERS  \S+ (Shift|ShiftImm|ShiftCl|Long\.Shift)\b", re.M)

# Each plant is a wrong rule: (file, text that is there once, replacement, where it must be seen).
X86_PLANTS = (
    # A shift whose count comes out as zero sets the flags.
    ("x86-model/x86/lean/X86/Insn/General/Shift.lean",
     "  when (k != 0) (flags a (f a))\n", "  flags a (f a)\n",
     SHIFTS),
    # A 32-bit shift by zero sets the flags, and no other width does. (An 8-bit one is not found: the compiler writes no shifts of 8 or 16 bits, so forms.tsv has none.)
    ("x86-model/x86/lean/X86/Insn/General/Shift.lean",
     "  when (k != 0) (flags a (f a))\n", "  when (k != 0 || size.bits == 32) (flags a (f a))\n",
     SHIFTS),
    # A write of 32 bits keeps the upper half of the register.
    ("x86-model/x86/lean/X86/Insn/ReadWrite.lean",
     "  setGpr g (if sz.bits <ᵇ 32 then Bits.splice old 0 v else Bits.zext 64 v)\n",
     "  setGpr g (Bits.splice old 0 v)\n",
     re.compile(r"^DIFFERS  \S+ (Mov|Alu|Unary|Bits|Imul)", re.M)),
)

# name: (machines, how to record, plants)
MODELS = {"x86": (("x86_64", "AMD64"), x86, X86_PLANTS)}


def run(command, **more):
    print("+", *command, flush=True)
    subprocess.run([str(part) for part in command], check=True, **more)


def compare(folder, program, arguments):
    """The code and the text of the comparison, by a program built from the model as it is now."""
    run(["lake", "build", program], cwd=folder)
    done = subprocess.run([str(folder / ".lake/build/bin" / program), *map(str, arguments)],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return done.returncode, done.stdout


def plant(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"the text to change is there {text.count(old)} times: {old}")
    return text.replace(old, new)


def judge(name, clean, planted, seen):
    """The problems of one model, from (code, text) of the two comparisons."""
    code, said = clean
    if code:
        return [f"{name}: the model differs from this processor, or a comparison is missing"]
    code, said = planted
    if code != 1 or not seen.search(said):
        return [f"{name}: the comparison did not find the wrong rule (it ended with {code}):\n{said[-4000:]}"]
    return []


def check(name, work, inputs, which):
    _, record, plants = MODELS[name]
    what = record(work, inputs, which)
    clean = compare(*what)
    print(clean[1], flush=True)
    if clean[0]:
        return judge(name, clean, clean, re.compile(""))
    found = []
    for file, old, new, seen in plants:
        path = ROOT / file
        before = path.read_bytes().decode("utf-8")
        path.write_bytes(plant(before, old, new).encode("utf-8"))
        try:
            planted = compare(*what)
        finally:
            path.write_bytes(before.encode("utf-8"))
        problems = judge(name, clean, planted, seen)
        found += problems
        if not problems:
            print(f"{name}: the wrong rule in {file} ({new.strip()}) is found in "
                  f"{planted[1].count('DIFFERS')} places", flush=True)
    return found


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("--inputs", type=int, default=0, help="states for each instruction")
    parser.add_argument("--portion", metavar="K/N", help="only the forms of line number K modulo N")
    parser.add_argument("--work", type=Path, help="where the recording goes")
    asked = parser.parse_args(argv)
    which = None
    if asked.portion:
        k, _, n = asked.portion.partition("/")
        which = (int(k), int(n))
        if not 0 <= which[0] < which[1]:
            parser.error("--portion wants K/N with 0 <= K < N")
    if platform.system() != "Linux" or platform.machine() not in MODELS[asked.model][0]:
        print(f"{asked.model} is compared on Linux on that processor; this is {platform.system()} on {platform.machine()}")
        return 2
    with tempfile.TemporaryDirectory() as temporary:
        work = (asked.work or Path(temporary)).resolve()
        work.mkdir(parents=True, exist_ok=True)
        found = check(asked.model, work, asked.inputs, which)
    print("\n".join(found), end="\n" if found else "")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
