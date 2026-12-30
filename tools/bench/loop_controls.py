#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Can the checker prove the loop unassisted? Compare with the same source and hand-written bounds."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from proposals import HEADER, prove, require

SOURCE = Path(__file__).with_name('loops.rt')
AUTO = 'pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n'
CASES = ('lower_bound', 'upper_bound', 'find', 'inward')
# A singleton interval is enough to expose both stalled loops. An empty slice exposes the bad end.
BUGS = [('lower_bound', 'lo = mid + 1;', 'lo = mid;', 'smaller'),
        ('upper_bound', 'hi = mid;', 'hi = mid + 1;', 'smaller'),
        ('find', 'hi = xs.len();', 'hi = xs.len() + 1;', 'init')]


def bounds(name):
    lo, hi = ('left', 'right') if name == 'inward' else ('lo', 'hi')
    return HEADER.replace('mod proofs ', 'mod invariants ') + f'''from Prim.Native.Nat use ◌-◌, ◌≤◌
from native.List use length
from Rattle.loops.crate.given use {name}-given
abbrev pub {name} {{𝓁}} : {name}-given {{𝓁, _}}
{name} = record {{
  loop-{lo} = λ now. (now.{lo} ≤ now.{hi}) × (now.{hi} ≤ length now.xs.now);
  loop-{lo}-measure = λ now. now.{hi} - now.{lo};
}}
'''


def inputs(source):
    manifest = {'name': 'loops', 'version': '0.1.0', 'crates': {'loops': {'path': '.', 'deps': ['std']}}}
    return {'Rattle.json': json.dumps(manifest).encode(), 'src/lib.rt': source.encode(), 'proofs/Lib.antt': AUTO.encode()}


def guess(kit, name, source):
    """Only bring the two proof files back. In particular don't reuse the search's target or sources."""
    tool = SOURCE.resolve().parents[2] / 'stack/cargo-rattle/cargo-rattle'
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / 'package'
        for rel, data in inputs(source).items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        start = time.monotonic()
        ran = subprocess.run([sys.executable, '-B', tool, 'prove', '--fill', '--offline', '--no-cache',
                              '--no-unfold', '-j', '2'], cwd=root, timeout=600, stdout=sys.stderr,
                             env={'HOME': tmp, 'PATH': os.defpath, 'LANG': 'C.UTF-8', 'RATTLE_COMPILER': str(kit)})
        require(ran.returncode == 0, f'{name}: --fill failed ({ran.returncode})')
        print(json.dumps({'function': name, 'search_seconds': round(time.monotonic() - start, 3)}), flush=True)
        return {rel: (root / rel).read_bytes() for rel in ('proofs/Lib.antt', 'proofs/Invariants.antt')}


def check(kit, name, source, mode, expected, guesses):
    files = inputs(source)
    if mode == 'fill':
        files.update(guesses[name])
    elif mode == 'written':
        files['proofs/Invariants.antt'] = bounds(name).encode()
    start = time.monotonic()
    goals, errors = prove(kit, files, files['proofs/Lib.antt'].decode())
    require(not errors, f'{name}: not a goal refusal: {errors[:1]}')
    require(all(g['crate'] == 'loops' and g['declaration'] == name for g in goals), 'unexpected goal owner')
    open_goals = [g['name'] for g in goals]
    print(json.dumps({'function': name, 'bound': mode, 'bug': expected,
                      'seconds': round(time.monotonic() - start, 3), 'open': open_goals}), flush=True)
    if expected:
        require(open_goals, f'{name}: accepted a planted bug!')
        if mode != 'none':
            require(any(expected in goal for goal in open_goals), f'{name}: did not expose {expected}')
    elif mode != 'none':
        require(not open_goals, f'{name}: the bounds did not prove')
    return not open_goals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    parser.add_argument('--require-inference', action='store_true', help='also require all four unaided successes')
    parser.add_argument('--fill', action='store_true',
                        help='also check this checkout’s proposed bounds on the originals and planted bugs')
    args = parser.parse_args()
    kit = args.kit.resolve()
    preamble, *functions = SOURCE.read_text().split('#[total]')
    cases = {}
    for name, fn in zip(CASES, functions, strict=True):
        require(fn.startswith(f'\npub fn {name}('), name)
        cases[name] = preamble + '#[total]' + fn
    for mode in ['none', 'written'] + (['fill'] if args.fill else []):
        guesses = {n: guess(kit, n, src) for n, src in cases.items()} if mode == 'fill' else {}
        passed = sum(check(kit, n, src, mode, None, guesses) for n, src in cases.items())
        for name, good, bad, reason in BUGS:
            require(cases[name].count(good) == 1, name)
            check(kit, name, cases[name].replace(good, bad), mode, reason, guesses)
        if mode == 'none':
            unaided = passed
    require(not args.require_inference or unaided == len(CASES), f'only {unaided} proved unaided')


if __name__ == '__main__':
    main()
