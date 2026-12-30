# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""nightly.yml, the jobs `kit` and `prove-kit`: the kit is made of what this commit proved, and it is judged apart from the checkout.

The steps that unpack the kit and that run the check are run here with bash and stand-ins for `docker` and `zstd`.
"""
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NIGHT = ROOT / ".github/workflows/nightly.yml"
MAKER = ROOT / "stack/cargo-rattle/make-prove-kit.py"


def job(name):
    """The text of one job, without the comments."""
    text = NIGHT.read_text(encoding="utf-8")
    body = text[text.index(f"\n  {name}:\n") + 1:]
    end = re.search(r"(?m)^  [A-Za-z0-9_-]+:\n", body[len(f"  {name}:\n"):])
    body = body[:len(f"  {name}:\n") + end.start()] if end else body
    return "".join(line for line in body.splitlines(True) if not line.lstrip().startswith("#"))


def script(body, step):
    """The script of the step with that name."""
    part = body[body.index(f"name: {step}\n"):]
    return textwrap.dedent(re.search(r"        run: \|\n((?:          .*\n|\n)+)", part).group(1))


class Kit(unittest.TestCase):
    def setUp(self):
        self.job = job("kit")

    def test_it_takes_the_compiler_of_this_night_and_names_its_commit(self):
        self.assertIn("needs: [changed, compiler]", self.job)
        self.assertIn("compiler: artifact\n", self.job)
        self.assertIn("SHA: ${{ github.sha }}\n", self.job)
        self.assertIn('--compiler build/rattle --commit "$SHA" --out "$package/prove"', self.job)
        self.assertNotIn("--allow-newer-sources", self.job)
        self.assertNotIn(" ref:", self.job)

    def test_a_step_that_fails_fails_the_job(self):
        for name in ("kit", "prove-kit"):
            body = job(name)
            self.assertNotIn("continue-on-error", body, name)
            # only `shell: bash` has pipefail, and the scripts have pipes
            self.assertEqual(body.count("        run: |\n"), body.count("        shell: bash\n"), name)

    def test_it_asks_bazel_for_the_steps_that_the_kit_is_made_of(self):
        spec = importlib.util.spec_from_file_location("make_prove_kit", MAKER)
        maker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(maker)
        words = re.search(r'mnemonic\("Rattle\(([\w|]+)\)"', self.job).group(1)
        self.assertEqual({"Rattle" + word for word in words.split("|")}, maker.MNEMONICS)
        # and with no cache: nothing in the kit says whether a result was made in this run
        self.assertIn("bazel build --config=small-disk --noshow_progress --curses=no //library/std //bazel:checked_linux_logic\n", self.job)
        self.assertIn("deps(//library/std:std) + deps(//bazel:checked_linux_logic))'", self.job)

    def test_the_sum_of_what_it_packed_leaves_the_job_as_an_output(self):
        self.assertIn("sha256: ${{ steps.pack.outputs.sha256 }}\n", self.job)
        self.assertIn('echo "sha256=$sum" >> "$GITHUB_OUTPUT"', self.job)

    def test_the_check_travels_apart_from_the_package(self):
        self.assertRegex(self.job, r"name: prove-kit\n +path: \$\{\{ runner\.temp \}\}/kit\.tar\.zst\n")
        self.assertRegex(self.job, r"name: prove-kit-check\n +path: \.github/scripts/prove_package\.py\n")


class ProveKit(unittest.TestCase):
    def setUp(self):
        self.job = job("prove-kit")

    def test_it_has_no_checkout_and_no_permission(self):
        self.assertIn("    permissions: {}\n", self.job)
        self.assertEqual(set(re.findall(r"uses: ([^@\s]+)", self.job)), {"actions/download-artifact"})

    def test_the_image_is_the_pinned_one_of_the_weekly_packages(self):
        weekly = (ROOT / ".github/workflows/nightly-packages.yml").read_text(encoding="utf-8")
        images = re.findall(r"(?:IMAGE|PYTHON): \S*(python@sha256:[0-9a-f]{64})", self.job + weekly)
        self.assertEqual(len(images), 2)
        self.assertEqual(images[0], images[1])

    def test_the_report_waits_for_both_jobs(self):
        needs = re.search(r"needs: \[([^\]]+)\]", job("report")).group(1).split(", ")
        self.assertIn("kit", needs)
        self.assertIn("prove-kit", needs)

    def play(self, step, folder, tools, **env):
        """Runs one step in FOLDER with the stand-ins TOOLS ({name: script}) first on the path."""
        for name in ("bash", "sha256sum", "tar"):
            if os.name == "nt" or not shutil.which(name):
                self.skipTest(f"{name} is not installed")
        programs = folder / "programs"
        programs.mkdir()
        for name, text in tools.items():
            (programs / name).write_text("#!/usr/bin/env bash\n" + text, encoding="utf-8")
            (programs / name).chmod(0o755)
        env = {**os.environ, "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}", "RUNNER_TEMP": str(folder), **env}
        part = self.job[self.job.index(f"name: {step}\n"):]
        shell = ["--noprofile", "--norc", "-eo", "pipefail"] if "        shell: bash\n" in part[:part.index("        run: |\n")] else ["-e"]
        return subprocess.run(["bash", *shell, "-c", script(self.job, step)], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)

    def unpack(self, folder, sha256=None):
        (folder / "kit").mkdir()
        (folder / "hello").write_text("hello", encoding="utf-8")
        with tarfile.open(folder / "kit/kit.tar.zst", "w") as tar:    # the stand-in of zstd hands it on as it is
            tar.add(folder / "hello", "rattle-x86_64-linux/hello")
        real = hashlib.sha256((folder / "kit/kit.tar.zst").read_bytes()).hexdigest()
        return self.play("Unpack the kit that was packed, and no other", folder, {"zstd": 'cat "${@: -1}"\n'}, SHA256=sha256 or real)

    def test_a_kit_with_another_sum_is_not_unpacked(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = self.unpack(Path(tmp), "0" * 64)
            self.assertNotEqual(done.returncode, 0, done.stdout)
            self.assertFalse(Path(tmp, "package").exists())

    def test_the_kit_with_the_right_sum_is_unpacked(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = self.unpack(Path(tmp))
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertEqual(Path(tmp, "package/rattle-x86_64-linux/hello").read_text(encoding="utf-8"), "hello")

    def check(self, folder, refused, answer=0):
        """Runs the last step with a `docker` that gets no image from the first REFUSED registries, and whose check exits with ANSWER."""
        docker = """echo "$*" >> "$RUNNER_TEMP/asked"
if [ "$1" = pull ] && [ "$(grep -c '^pull' "$RUNNER_TEMP/asked")" -le "$REFUSED" ]; then echo "Data limit exceeded"; exit 1; fi
if [ "$1" = run ]; then echo "FAILED  false: x"; exit "$ANSWER"; fi
"""
        done = self.play("Prove, refuse, and stop at a damaged kit", folder, {"docker": docker}, REFUSED=str(refused), ANSWER=str(answer),
                         PYTHON="python@sha256:1", GITHUB_STEP_SUMMARY=str(folder / "summary"))
        return done, (folder / "asked").read_text(encoding="utf-8").splitlines()

    def test_a_registry_that_refuses_is_not_the_answer_of_the_check(self):
        places = ["public.ecr.aws/docker/library", "mirror.gcr.io/library", "docker.io/library"]
        for refused in range(4):
            with self.subTest(refused=refused), tempfile.TemporaryDirectory() as tmp:
                done, asked = self.check(Path(tmp), refused)
                pulls = [f"pull --quiet {place}/python@sha256:1" for place in places[:refused + 1]]
                self.assertEqual([line for line in asked if line.startswith("pull")], pulls)
                self.assertEqual(done.returncode, 1 if refused == 3 else 0, done.stdout)
                if refused == 3:
                    self.assertEqual(asked, pulls)
                    self.assertIn("so the kit was not judged", done.stdout)
                else:
                    self.assertIn(f" {places[refused]}/python@sha256:1 python3 ", asked[-1])

    def test_the_answer_of_the_check_is_the_answer_of_the_job_and_is_in_the_summary(self):
        for answer in (0, 1):
            with self.subTest(answer=answer), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                done, asked = self.check(folder, 0, answer)
                self.assertEqual(done.returncode, answer, done.stdout)
                self.assertIn("FAILED  false: x", (folder / "summary").read_text(encoding="utf-8"))
                asked = asked[-1]
                self.assertIn(" --network none --cap-drop ALL --security-opt no-new-privileges --pids-limit 1024 -u 1000:1000 ", asked)
                self.assertIn(f" -v {folder}/package:/package:ro -v {folder}/check:/check:ro public.ecr.aws/docker/library/python@sha256:1 ", asked)
                self.assertTrue(asked.endswith(" python3 -B /check/prove_package.py run /package/rattle-x86_64-linux"), asked)


if __name__ == "__main__":
    unittest.main()
