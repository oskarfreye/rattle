#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What a live script hands a person's own token to is pinned: python3 -B .github/scripts/test_live_scripts.py"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def commands(path):
    """The commands of a script, a line that goes on with `\\` joined to the next."""
    return path.read_text(encoding="utf-8").replace("\\\n", " ").split("\n")


class TokenToAContainer(unittest.TestCase):
    def test_an_image_that_gets_a_token_is_named_by_its_digest(self):
        found = []
        for path in ROOT.glob("stack/*/live/*.sh"):
            lines = commands(path)
            digests = {m[1] for line in lines for m in [re.match(r"(\w+)=[^ ]+@sha256:[0-9a-f]{64}$", line)] if m}
            for line in lines:
                if "print-access-token" in line and "dk run" in line:
                    image = re.search(r'--entrypoint \S+ (\S+)', line)[1]
                    found.append(path.name)
                    self.assertTrue(image.strip('"').lstrip("$") in digests or "@sha256:" in image, (path.name, image))
        self.assertEqual(found, ["gcp-iac.sh"])

    def test_the_provider_is_the_one_of_the_lock_file(self):
        text = (ROOT / "stack/deploy/live/gcp-iac.sh").read_text(encoding="utf-8")
        inits = [line for line in text.split("\n") if line.startswith("tf init ")]
        self.assertEqual(len(inits), 1)
        self.assertIn("-lockfile=readonly", inits[0])
        self.assertIn('> .terraform.lock.hcl; tofu "$@"', text)
        lock = (ROOT / "stack/deploy/live/gcp-iac.lock.hcl").read_text(encoding="utf-8")
        self.assertIn('provider "registry.opentofu.org/hashicorp/google"', lock)
        self.assertRegex(lock, r'"zh:[0-9a-f]{64}"')


if __name__ == "__main__":
    unittest.main()
