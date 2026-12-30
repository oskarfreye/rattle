#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Does `cargo-rattle prove` work from the published Linux package, on a machine that has no checkout? Used by
.github/workflows/prove-package.yml, and by nightly.yml for the package that the night makes of main.

  prove_package.py fetch DEST [--repo OWNER/NAME] [--tag TAG]
      Downloads the newest published Rattle package for Linux (the newest release that is not a draft and has one),
      checks its sha256 against the release's SHA256SUMS and against the digest that GitHub holds for the asset, and
      unpacks it into DEST/rattle-x86_64-linux. Prints the tag and the sums.
  prove_package.py run PACKAGE [--plant NAME]
      Runs `cargo-rattle prove --message-format json` in packages that `cargo-rattle new --lib` makes, with only the
      package's own files and the system's on the path and an empty home, and compares each answer with the one it must be:
        proved   the package as `new` makes it: proved
        false    the same folder, with a contract that its code does not keep, in a file older than the one that was
                 proved: refused, with exit status 101 and the goal of that contract
        again    the same folder with the first text again: proved
        new      a new folder, with the false contract from the start: refused in the same way as `false`
        hole     another new folder, with an answer in proofs/ that is a `?`: refused, with exit status 101 and the hole
        byte     the first folder, with one byte changed in a file of the proof kit that the first proof was given: failed,
                 with that file named, before any step
        missing  the same without that file: failed in the same way
      Exit status 0 only if each did what is written above. The kit of PACKAGE itself is not changed: the last two use a
      copy, of hard links where the file system has them.
  --plant NAME breaks one of these inputs on purpose, so that the check is seen to fail: true-refused (the true package
  gets the false contract), false-accepted (the false one keeps the true contract), again-refused (the false contract
  stays), new-accepted (the new folder gets the true contract), hole-closed (the hole is not written), byte-kept (no
  byte is changed), file-kept (the file is not taken away).

This shows a broken kit or an answer that turned. It does not show that the checker is sound.

Standard library only (Python 3.11 or later, as `cargo-rattle` needs).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

NAME = "hello"
CONTRACT = "ensures { result \u2261 x + x }"
FALSE_CONTRACT = "ensures { result \u2261 x + x + 1 }"
# An answer in proofs/ that is a hole: the default tactic is still there, and this goal is not left to it.
HOLE = (
    "\nfrom RattleGenerated.Prelude use ThisTarget\n"
    "mod proofs \u2983this_target : ThisTarget\u2984 where\n"
    f"from Rattle.{NAME}.crate.needs use double-returns-goal\n"
    "pub double-returns {\U0001d4c1} : double-returns-goal {\U0001d4c1}\n"
    "double-returns known = ?\n"
)
PLANTS = ("true-refused", "false-accepted", "again-refused", "new-accepted", "hole-closed", "byte-kept", "file-kept")
# The verdict and the exit status that each case must have.
WANTED = {
    "proved": ("proved", 0),
    "false": ("refused", 101),
    "again": ("proved", 0),
    "new": ("refused", 101),
    "hole": ("refused", 101),
    "byte": ("failed", 1),
    "missing": ("failed", 1),
}
JSON_VERSION = 1  # of the lines of `--message-format json` (stack/cargo-rattle/PROVE-JSON.md)
# What `prove` says of the damaged file, after its name.
DAMAGE = {"byte": "differs from the proof kit's hash", "missing": "is missing from the proof kit"}
DAY = 24 * 60 * 60 * 10**9  # in nanoseconds
ARCHIVES = ("rattle-x86_64-linux.tar.xz", "rattle-x86_64-linux.tar.gz")
SECONDS = 900


def fail(text):
    sys.exit(f"prove_package.py: {text}")


def get(url, token=None):
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "prove-package-check"})
    if token and url.startswith("https://api.github.com/"):
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=120) as answer:
        return answer.read()


def newest_release(releases, tag=None):
    """The release to take: with --tag that one, else the newest one that is not a draft and holds a Linux package."""
    candidates = [r for r in releases if not r.get("draft") and any(a.get("name") in ARCHIVES for a in r.get("assets", []))]
    if tag:
        candidates = [r for r in candidates if r.get("tag_name") == tag]
    if not candidates:
        fail("no release that is published and holds a Rattle package for Linux" + (f" with the tag {tag}" if tag else ""))
    return max(candidates, key=lambda r: r.get("published_at") or "")


def sums_of(text):
    """{file name: sha256} from sha256sum lines `HEX *NAME` (or `HEX  NAME`)."""
    found = {}
    for line in text.splitlines():
        m = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line.strip())
        if m:
            found[m.group(2)] = m.group(1)
    return found


def outside(members, top="rattle-x86_64-linux"):
    """The first member that does not stay in the folder `top`, or None, among members whose first part is `top`.
    Extraction is confined to the folder above it, so a name or a link with `..` could still write beside the package."""
    for m in members:
        parts = m.name.split("/")
        if ".." in parts or m.name.startswith("/"):
            return m.name
        if m.issym() or m.islnk():
            to = m.linkname.split("/")
            if m.linkname.startswith("/") or ".." in to or (m.islnk() and to[0] != top):
                return f"{m.name} -> {m.linkname}"
    return None


def fetch(args):
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    releases = json.loads(get(f"https://api.github.com/repos/{args.repo}/releases?per_page=30", token))
    release = newest_release(releases, args.tag)
    asset = next(a for a in release["assets"] if a["name"] in ARCHIVES)
    wanted = []
    digest = asset.get("digest") or ""
    if digest.startswith("sha256:"):
        wanted.append(("the digest that GitHub holds for the asset", digest[len("sha256:"):]))
    listed = next((a for a in release["assets"] if a["name"] == "SHA256SUMS"), None)
    if listed:
        value = sums_of(get(listed["browser_download_url"], token).decode("utf-8", "replace")).get(asset["name"])
        if value:
            wanted.append(("SHA256SUMS of the release", value))
    if not wanted:
        fail(f"the release {release['tag_name']} names no sha256 for {asset['name']}: nothing to check the download against")
    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / asset["name"]
    start = time.monotonic()
    request = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "prove-package-check"})
    sha = hashlib.sha256()
    with urllib.request.urlopen(request, timeout=300) as answer, open(archive, "wb") as out:
        for block in iter(lambda: answer.read(1 << 20), b""):
            sha.update(block)
            out.write(block)
    got = sha.hexdigest()
    for what, value in wanted:
        if value != got:
            fail(f"the download has sha256 {got}, and {what} says {value}")
    print(f"release {release['tag_name']}, {asset['name']}: {archive.stat().st_size} bytes in {time.monotonic() - start:.0f} s, "
          f"sha256 {got} (agrees with {' and '.join(w for w, _ in wanted)})")
    start = time.monotonic()
    with tarfile.open(archive) as tar:
        tops = {m.name.split("/", 1)[0] for m in tar.getmembers() if m.name}
        if tops != {"rattle-x86_64-linux"}:
            fail(f"the archive's top folders are {sorted(tops)}, not only rattle-x86_64-linux")
        stray = outside(tar.getmembers())
        if stray is not None:
            fail(f"the archive has a member or a link that leaves rattle-x86_64-linux: {stray!r}")
        tar.extractall(dest, filter="data")
    archive.unlink()
    print(f"unpacked in {time.monotonic() - start:.0f} s")
    print(f"tag={release['tag_name']}")


def clean_env(home):
    """The system's folders, an empty home, nothing that points at a checkout or a compiler."""
    return {"PATH": "/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8", "TMPDIR": str(home)}


def cargo(package, folder, env, *argv):
    started = time.monotonic()
    try:
        done = subprocess.run([sys.executable, str(Path(package) / "cargo-rattle"), *argv], cwd=folder, env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=SECONDS)
    except subprocess.TimeoutExpired:
        return None, "", f"no answer within {SECONDS} s", time.monotonic() - started
    return done.returncode, done.stdout, done.stderr, time.monotonic() - started


def is_number(value, wanted):
    """Is it that whole number? To Python `true` and `1.0` are 1 too."""
    return type(value) is int and value == wanted


def read_answer(out):
    """(lines, problems) of what `prove --message-format json` printed. A line that this script can't be sure to understand
    is a problem: a new version may have a new word for a verdict."""
    lines, problems = [], []
    for number, text in enumerate(out.splitlines(), 1):
        try:
            line = json.loads(text)
        except ValueError:
            line = None
        if not isinstance(line, dict):
            problems.append(f"line {number} of the output is no JSON object: {text[:100]!r}")
        elif not is_number(line.get("version"), JSON_VERSION):
            problems.append(f"line {number} of the output has version {line.get('version')!r}, and this script knows {JSON_VERSION}")
        else:
            lines.append(line)
    ends = [n for n, line in enumerate(lines) if line.get("reason") == "prove-finished"]
    if not problems and ends != [len(lines) - 1]:
        problems.append("the output does not end with its one `prove-finished` line")
    return lines, problems


def judge(case, status, out, err, damaged=None):
    """What is wrong with the answer of `prove` for this case: a list of problems, empty if it is as it must be."""
    lines, problems = read_answer(out)
    if problems:
        return problems
    end = lines[-1]
    verdict, wanted = WANTED[case]
    if end.get("verdict") != verdict:
        problems.append(f"the verdict is {end.get('verdict')!r}, not {verdict!r}")
    if status != wanted:
        problems.append(f"the exit status is {status}, not {wanted}")
    if not is_number(end.get("exit_status"), status):
        problems.append(f"the last line says exit status {end.get('exit_status')!r}, and it was {status}")
    goals = [(g.get("declaration"), g.get("name"), g.get("status")) for g in lines if g.get("reason") == "goal"]
    errors = [e for e in lines if e.get("reason") == "error" and e.get("severity") != "warning"]
    if not (is_number(end.get("goals"), len(goals)) and is_number(end.get("errors"), len(errors))):
        problems.append(f"the last line counts {end.get('goals')!r} goals and {end.get('errors')!r} errors, "
                        f"and the output has {len(goals)} and {len(errors)}")
    trusted = [key for key in ("axioms", "assumed", "taken") if end.get(key)]
    if trusted:
        problems.append(f"the answer rests on more than the package: {trusted}")
    if goals != ([("double", "returns", "refused")] if case in ("false", "new") else []):
        problems.append(f"the open goals are {goals}")
    if case == "hole":
        if [(e.get("file"), str(e.get("message")).startswith("this hole needs")) for e in errors] != [("proofs/Lib.antt", True)]:
            problems.append(f"the hole in proofs/Lib.antt is not the one error: {[e.get('message') for e in errors]}")
    elif errors:
        problems.append(f"there are errors: {[e.get('message') for e in errors]}")
    if verdict != "proved" and f"Proved `{NAME}`" in err:
        problems.append("the text for a person says `Proved`")
    if verdict == "failed":
        if f"{damaged} {DAMAGE[case]}" not in str(end.get("message")):
            problems.append(f"the message does not say that {damaged} {DAMAGE[case]}: {end.get('message')!r}")
        if steps(err):
            problems.append("a step ran before the damage was found")
    return problems


def steps(err):
    """The commands of the compiler that `prove --verbose` printed."""
    return re.findall(r"(?m)^ *Running `(.*)`$", err)


def given_file(package, err):
    """A result in the proof kit that the proof of the package was given: the first one that its `theorem` step names.
    A damaged file that nothing reads would say nothing about the check."""
    kit = Path(package) / "prove"
    listed = json.loads((kit / "KIT.json").read_text(encoding="utf-8"))["files"]
    for step in steps(err):
        if step.startswith(f"{Path(package) / 'rattle'} theorem "):
            for name in re.findall(re.escape(f"{kit}/") + r"(prebuilt/\S+)", step):
                if name in listed:  # not a folder
                    return name
    return None


def link(source, to):
    try:
        os.link(source, to)
    except OSError:  # another file system, or one without hard links
        shutil.copy2(source, to)


def copy_package(package, copy):
    """A copy whose files may be links to those of `package`. Its folders can be written, so that a file can be replaced and the
    copy removed: with a folder that can't, the removal changes the modes of the files, and those are the package's too."""
    shutil.copytree(package, copy, symlinks=True, copy_function=link)
    for folder, _, _ in os.walk(copy):
        os.chmod(folder, 0o700)


def damage(package, copy, name, case, plant):
    """Makes the file `name` of the kit in `copy` the one of this case, and says what was done. The file is always replaced:
    it may be a link to the one in `package`."""
    source, file = Path(package) / "prove" / name, Path(copy) / "prove" / name
    file.unlink(missing_ok=True)
    if (case, plant) in (("byte", "byte-kept"), ("missing", "file-kept")):
        shutil.copy2(source, file)
        return f"{name} is as it was"
    if case == "missing":
        return f"{name} is taken away"
    data = bytearray(source.read_bytes())
    at = len(data) // 2
    data[at] ^= 0xFF
    file.write_bytes(data)
    shutil.copystat(source, file)  # the same size and time: only its bytes tell
    return f"byte {at} of {name} is changed"


def make_package(package, folder, env, name=NAME):
    status, out, err, _ = cargo(package, folder, env, "new", name, "--lib")
    if status != 0:
        fail(f"`cargo-rattle new {name} --lib` exited with {status}: {(out + err).strip()[-300:]}")
    return Path(folder) / name


def edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        fail(f"{path} has no single `{old}` to change: the package's template has changed")
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def show(case, status, seconds, problems, text, note):
    """One answer, printed when it is there: a later one may take the rest of the job's time."""
    print(f"{'FAILED' if problems else 'ok    '}  {case}: exit status {status}, {seconds:.1f} s{', ' + note if note else ''}")
    for problem in problems:
        print(f"        {problem}")
    if problems:
        print("        the last lines of the output:")
        for line in text.strip().splitlines()[-12:]:
            print(f"        | {line[:200]}")
    sys.stdout.flush()


def run(args):
    package = Path(args.package).resolve()
    for needed in ("cargo-rattle", "rattle", "prove/KIT.json"):
        if not (package / needed).exists():
            fail(f"{package / needed} is not there: this is not a Rattle package for Linux")
    results = []

    def add(*result):
        results.append(result)
        show(*result)

    def prove(case, folder, of=package, damaged=None, note=""):
        status, out, err, seconds = cargo(of, folder, env, "prove", "--verbose", "--message-format", "json")
        add(case, status, seconds, judge(case, status, out, err, damaged), out + err, note)
        return err

    with tempfile.TemporaryDirectory(prefix="prove-package-") as tmp:
        tmp = Path(tmp)
        home = tmp / "home"
        home.mkdir()
        env = clean_env(home)
        for name in ("one", "new", "hole"):
            (tmp / name).mkdir()

        # One folder, three answers: an answer that is kept in the folder from the run before would show here.
        folder = make_package(package, tmp / "one", env)
        lib = folder / "src/lib.rt"
        true, time_of_true = lib.read_text(encoding="utf-8"), lib.stat().st_mtime_ns
        if args.plant == "true-refused":
            edit(lib, CONTRACT, FALSE_CONTRACT)
        err = prove("proved", folder)
        lib.write_text(true, encoding="utf-8", newline="\n")
        if args.plant != "false-accepted":
            edit(lib, CONTRACT, FALSE_CONTRACT)
        os.utime(lib, ns=(time_of_true - DAY, time_of_true - DAY))
        prove("false", folder)
        if args.plant != "again-refused":
            lib.write_text(true, encoding="utf-8", newline="\n")
        os.utime(lib, ns=(time_of_true, time_of_true))
        prove("again", folder)

        # And a false contract where nothing was proved before.
        folder_of_new = make_package(package, tmp / "new", env)
        if args.plant != "new-accepted":
            edit(folder_of_new / "src/lib.rt", CONTRACT, FALSE_CONTRACT)
        prove("new", folder_of_new)

        folder_of_hole = make_package(package, tmp / "hole", env)
        if args.plant != "hole-closed":
            with open(folder_of_hole / "proofs/Lib.antt", "a", encoding="utf-8", newline="\n") as f:
                f.write(HOLE)
        prove("hole", folder_of_hole)

        name = given_file(package, err)
        copy = tmp / "damaged"
        if name is not None:
            copy_package(package, copy)
        for case in ("byte", "missing"):
            if name is None:
                add(case, None, 0, ["not run: the first proof names no result of the proof kit in its `theorem` step"], "", "")
                continue
            note = damage(package, copy, name, case, args.plant)
            prove(case, folder, copy, name, note)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and not args.plant:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### `cargo-rattle prove`, from the package alone\n\n| Case | Expected | Exit status | Seconds | Result |\n|---|---|---|---|---|\n")
            for case, status, seconds, problems, _, note in results:
                verdict, wanted = WANTED[case]
                result = "**" + "; ".join(problems).replace("|", "\\|") + "**" if problems else "as expected"
                f.write(f"| {case}{' (' + note + ')' if note else ''} | {verdict} ({wanted}) | {status} | {seconds:.1f} | {result} |\n")
    return 1 if any(problems for _, _, _, problems, _, _ in results) else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("dest")
    f.add_argument("--repo", default="rattle-foundation/rattle")
    f.add_argument("--tag")
    r = sub.add_parser("run")
    r.add_argument("package")
    r.add_argument("--plant", choices=PLANTS)
    args = parser.parse_args()
    if args.command == "fetch":
        fetch(args)
        return 0
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
