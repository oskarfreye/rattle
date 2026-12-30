#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Build the compiler after an edit in rattle/compiler or rattle/library, only what the edit reaches.

    python3 tools/quick.py                             # the compiler, as a dev build
    python3 tools/quick.py --run FILE.rt               # and compile and run a program with it
    python3 tools/quick.py -- COMMAND [ARG...]         # and run a command, which finds the compiler in $RATTLE
    python3 tools/quick.py --level O3 --run FILE.rt    # the same at O3

The work is in incremental/ (incremental/README.md says more); this is the name to run. What this makes is no fixed
point, and it proves nothing: rattle/bootstrap.sh stays the check before a release."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "incremental"))

import build  # noqa: E402

if __name__ == "__main__":
    sys.exit(build.main(sys.argv[1:]))