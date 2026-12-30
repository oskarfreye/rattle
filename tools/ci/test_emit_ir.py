# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""antt/tools: the rustc wrapper of the recursion audit asks for the IR of exactly the audited crates."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "antt" / "tools"


@unittest.skipUnless(shutil.which("bash") and sys.platform != "win32", "needs bash on Linux or a Mac")
class EmitIr(unittest.TestCase):
    def asked(self, *args):
        env = dict(os.environ, AUDIT_CRATES="antt-terms antt-elab", AUDIT_DIR="/out")
        out = subprocess.run([shutil.which("bash"), str(TOOLS / "recursion-audit/emit-ir.sh"), "echo", *args],
                             env=env, capture_output=True, text=True, check=True)
        return out.stdout.split()[len(args):]

    def test_an_audited_crate_writes_its_ir(self):
        self.assertEqual(self.asked("--crate-name", "antt_terms", "--emit=dep-info,metadata"),
                         ["--emit=llvm-ir=/out/antt-terms.ll", "-C", "symbol-mangling-version=v0"])

    def test_another_library_makes_its_ir_and_throws_it_away(self):
        self.assertEqual(self.asked("--crate-name", "serde", "--emit=dep-info,metadata"), ["--emit=llvm-ir=/dev/null"])

    def test_a_build_script_is_left_as_it_is(self):
        self.assertEqual(self.asked("--crate-name", "build_script_build", "--emit=dep-info,link"), [])


# Stands in for antt and antt-core: fails for the folder that FAIL names.
PROGRAM = """#!/usr/bin/env bash
folder=${@: -1}
if [[ $1 == check ]]; then mkdir -p "$ANTT_CACHE_DIR"; kind=antt; else folder=${folder%/cache} kind=core; fi
[[ ${FAIL:-} != "$kind:${folder##*/}" ]] || { echo planted; exit 7; }
"""


if __name__ == "__main__":
    unittest.main()
