# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""A workspace of these programs holds no symbolic link: a text or a report written through one would land outside it. Each program here that writes
asks first."""

import os
import sys


def refuse_links(*folders):
    """Stops the program if a link stands below one of the folders. A folder that is not there holds none."""
    for folder in folders:
        for at, below, names in os.walk(folder):
            for path in (os.path.join(at, it) for it in below + names):
                if os.path.islink(path):
                    sys.exit(
                        f"{path} is a symbolic link; a workspace of these programs may hold none"
                    )
