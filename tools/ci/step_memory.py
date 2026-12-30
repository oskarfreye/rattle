#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Which proof steps take more memory than the rules measured for them (rattle/bazel/proofs.bzl)?

    cd rattle
    python3 ../tools/ci/step_memory.py //tests/dialect/...                     # builds the targets and watches their steps
    python3 ../tools/ci/step_memory.py --option=--define=checked=off TARGET..  # any option of `bazel build`

Bazel starts a step when the memory that it reserves is free. The rules reserve a share of the figure they
measured for a step — 80 % of it for most steps — so a step can take more than it reserves and still be within
its figure: an ordinary theorem reserves 3520 of the figure 4400, and one that takes 4000 MB is within its figure
and healthy. This reads the peak of every step that runs (VmHWM in /proc), grows the reservation in `bazel aquery`
back to the figure the rules measured for it, and exits with 1 if a step took more than that figure: a step above
its figure took more than the rules measured for it, and the plan that keeps the steps beside it within a
machine's memory no longer holds. The remedy is the crate's `proof_megabytes`, which it prints — for a contracts
or typing step of a large crate the figure is proofs.bzl's, which that attribute does not reach.

A step that Bazel has done already doesn't run, so it isn't measured: the last line says how many were. A step whose growth
came after the last reading, or whose sandbox lies outside Bazel's output base, is not seen either. A step with no
reservation in `bazel aquery` is not judged, and the run still exits with 1 for it. Linux only, standard library only.
"""
import argparse
import math
import os
import re
import subprocess
import sys
import threading
import time

STEPS = ("contracts", "theorem", "typing", "verdict")
# How often the processes are read, in seconds. A step runs for a second or more, and VmHWM is its highest value so far.
EVERY = 0.03
# A process is a shell or a sandbox at first and becomes the compiler, so its command line is read this many times.
LOOKS = 10
# Round the suggested reservation up to a multiple of this many MB.
ROUND = 100
# The share of its figure that a step reserves (rattle/bazel/proofs.bzl, _RESERVED_PERCENT), so the figure the rules
# measured for a step is the reservation grown back by it. A step above that figure took more than the rules measured.
# The library's contracts, theorem and typing steps reserve 135 % of their figure (_RESERVED_LIBRARY_PERCENT), not
# 80 %, and the tool reads them at that share, told from the target's label, so no step is read too leniently.
RESERVED_PERCENT = 80
RESERVED_LIBRARY_PERCENT = 135
# The steps of a library crate that reserve the larger share (proofs.bzl: _LARGE_MEGABYTES).
LIBRARY_STEPS = ("contracts", "theorem", "typing")


def is_library_target(target):
    """Whether an `aquery` target is a crate in its own folder of //library, as proofs.bzl's is_library asks: the
    package is library/NAME and the target's name, before any dot and suffix, is NAME. `//library/core:core` and
    `//library/core:core.tests` are the library's; `//library/core:other` is not."""
    package, colon, name = target.partition(":")
    if not colon or not package.startswith("//library/"):
        return False
    return name.partition(".")[0] == package[len("//library/"):]


def reserved_percent(kind, target):
    """The library's contracts, theorem and typing reserve 135 % of their figure, every other step 80 %."""
    return RESERVED_LIBRARY_PERCENT if is_library_target(target) and kind in LIBRARY_STEPS else RESERVED_PERCENT


def step_of(words):
    """The kind of step and the output of a compiler's command line, or None."""
    for before, word in zip(words, words[1:]):
        if word in STEPS and os.path.basename(before) == "rattle" and "--output" in words[:-1]:
            return word, words[words.index("--output") + 1]
    return None


def peak_of(status):
    """The peak in MB in the text of /proc/PID/status. A process that has ended has none. Bazel counts memory in
    units of 1024 * 1024 bytes, and VmHWM is in kB, so the peak in those units is the kB value over 1024."""
    found = re.search(r"^VmHWM:\s+(\d+) kB", status, re.M)
    return int(found[1]) / 1024 if found else 0


class Watch(threading.Thread):
    """Reads the peaks of the steps that run below `folder`, Bazel's output base, until it is stopped."""

    def __init__(self, folder, proc="/proc"):
        super().__init__(daemon=True)
        self.folder, self.proc = os.path.realpath(folder) + "/", proc
        self.steps, self.looks, self.peaks, self.ended = {}, {}, {}, threading.Event()

    def look(self):
        there = {name for name in os.listdir(self.proc) if name.isdigit()}
        self.steps = {name: step for name, step in self.steps.items() if name in there}
        self.looks = {name: self.looks.get(name, 0) + 1 for name in there}
        for name in there:
            try:
                if name not in self.steps and self.looks[name] <= LOOKS:
                    with open(f"{self.proc}/{name}/cmdline", "rb") as f:
                        step = step_of(f.read().decode("utf-8", "replace").split("\0"))
                    if step and os.readlink(f"{self.proc}/{name}/cwd").startswith(self.folder):
                        self.steps[name] = step
                if name in self.steps:
                    with open(f"{self.proc}/{name}/status") as f:
                        peak = peak_of(f.read())
                    self.peaks[self.steps[name]] = max(peak, self.peaks.get(self.steps[name], 0))
            except OSError:
                continue

    def run(self):
        while not self.ended.wait(EVERY):
            self.look()


def reservations(text):
    """Each output's target and reservation in MB, from the text of `bazel aquery`."""
    found = {}
    for action in re.split(r"^action ", text, flags=re.M):
        target = re.search(r"^\s+Target: (\S+)", action, re.M)
        outputs = re.search(r"^\s+Outputs: \[(.*)\]", action, re.M)
        memory = re.search(r"resources:memory:(\d+)", action)
        if target and outputs and memory:
            for output in outputs[1].split(", "):
                found[output] = target[1], int(memory[1])
    return found


def remedy(kind, needed):
    """What to set for a step above its figure. `proof_megabytes` reaches a theorem or a verdict step, and a contracts
    or typing step of a crate that is not large; a large crate's contracts and typing take proofs.bzl's figure, which
    the attribute does not reach, so saying only the attribute would send them back to the same failure."""
    if kind in ("theorem", "verdict"):
        return f"Set proof_megabytes = {needed}."
    return (f"Set proof_megabytes = {needed} in a crate that is not large; a large crate's {kind} takes its figure "
            "from proofs.bzl, which that attribute does not reach.")


def report(peaks, reserved):
    """The lines to print, and how many steps are above their figure."""
    lines, above, unknown = [], 0, 0
    for kind in STEPS:
        mine = sorted(((peak, output) for (step, output), peak in peaks.items() if step == kind), reverse=True)
        if mine:
            highest = ", ".join(f"{peak:.12g}" for peak, _ in mine[:3])
            lines.append(f"{kind}: {len(mine)} steps, the highest peaks {highest} MB")
        for peak, output in mine:
            if output not in reserved:
                unknown += 1
                continue
            target, memory = reserved[output]
            # The rules reserve a share of the figure they measured for a step, so the figure is the reservation
            # grown back; a step above the figure took more than the rules measured for it.
            percent = reserved_percent(kind, target)
            figure = memory * 100 // percent
            if peak > figure:
                above += 1
                # The figure is a whole number of MB. Round the peak up first, or a fraction can still put
                # the step above the figure after the suggested reservation is applied.
                needed = math.ceil(math.ceil(peak) * percent / (100 * ROUND)) * ROUND
                lines.append(f"  {target}: its {kind} took {peak:.12g} MB, above the {figure} MB figure the rules "
                             f"measured for it (it reserves {memory}). {remedy(kind, needed)}")
    if unknown:
        lines.append(f"{unknown} steps have no reservation in `bazel aquery`, so they are not judged")
    lines.append(f"{len(peaks)} steps ran and were measured, {above} took more than their figure")
    return lines, above + unknown


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bazel", default="bazel", help="the command to call")
    parser.add_argument("--option", action="append", default=[], help="an option of `bazel build`, as --option=--jobs=4")
    parser.add_argument("targets", nargs="+")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        sys.exit("step_memory.py reads /proc, so it needs Linux")

    base = subprocess.run([args.bazel, "info", "output_base"], stdout=subprocess.PIPE, text=True, check=True).stdout.strip()
    watch = Watch(base)
    watch.start()
    built = subprocess.run([args.bazel, "build", *args.option, "--", *args.targets]).returncode
    watch.ended.set()
    watch.join()

    query = 'mnemonic("Rattle(%s)", deps(%s))' % ("|".join(step.title() for step in STEPS), " + ".join(args.targets))
    text = subprocess.run([args.bazel, "aquery", *args.option, query], stdout=subprocess.PIPE, text=True, check=True).stdout
    lines, wrong = report(watch.peaks, reservations(text))
    print("\n".join(lines))
    if not watch.peaks:
        print("No proof step ran, so nothing was measured. `bazel clean` has them run again.")
    sys.exit(built or (1 if wrong else 0))


if __name__ == "__main__":
    main()
