# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What the harness does with a shared SCRATCH, a project name that is a path, and a library that nothing can be mutated in:
    python3 tools/shared_folders_test.py
The planted folders are open to everybody's writing, and as root they are also another account's, as an attacker's would be. Unix only."""
import os, subprocess, sys, tempfile
from pathlib import Path
tools = Path(__file__).resolve().parent
if not hasattr(os, "getuid"):
    sys.exit("needs Unix: the check is of a folder's owner and mode")
def plant(folder):
    if os.geteuid() == 0:
        os.chown(folder, 65534, 65534)
    folder.chmod(0o777)
failed = []
def run(code, scratch, seconds=60):
    env = dict(os.environ, SCRATCH=str(scratch), PYTHONDONTWRITEBYTECODE="1")
    try:
        return subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(tools)!r})\n" + code], env=env, capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return None
def say(good, what):
    print("ok  " if good else "FAIL", what)
    failed.extend([] if good else [what])

# 60: a mutants folder that another account made, with a link in it
base = Path(tempfile.mkdtemp()); base.chmod(0o755)
victim = base / "victim"; victim.write_text("keep")
for name in ("rattle-kernel-mutants", f"rattle-kernel-mutants-{os.getuid()}"):
    d = base / name; d.mkdir(); os.symlink(victim, d / "x.level.0.core.antt"); plant(d)
done = run("import mutate, fixtures as f\nmutate.mutated_files = lambda: [f.OWN / 'x']\nf.in_parallel = lambda g, xs: [g(x) for x in xs]\n"
           "f.name_of = lambda p: 'x.core.antt'\nmutate.mutants_of = lambda p: [('level', 0, 'planted')]\nmutate.written()\n", base)
say(victim.read_text() == "keep" and "only you" in done.stderr, "60 another account's mutants folder is refused")
# 53: the same for the folders of the controls, where programs are built and run
for name in ("rattle-kernel-controls", "rattle-kernel-programs"):
    base = Path(tempfile.mkdtemp()); base.chmod(0o755)
    for d in (base / name, base / f"{name}-{os.getuid()}"):
        d.mkdir(); plant(d)
    env = f"import os; os.environ['TMPDIR'] = {str(base)!r}\n"
    done = run(env + "import controls, subprocess\nran = []\nsubprocess.run = lambda *a, **k: sys.exit('BUILD RAN')\nsys.argv = ['c', 'build']\ncontrols.main()\n", base)
    say("BUILD RAN" not in done.stderr and "only you" in done.stderr, f"53 another account's {name} is refused")
# 82: a project whose name is a path
base = Path(tempfile.mkdtemp())
(base / "p" / "src").mkdir(parents=True); (base / "p" / "src" / "A.antt").write_text("")
for name in ("../../escape", "/tmp/escape"):
    (base / "p" / "antt-project.json").write_text('{"name": "%s"}' % name)
    done = run(f"import library\nlibrary.modules_of([{str(base)!r}])\n", base)
    say(done.returncode != 0 and "path in it" in done.stderr, f"82 the project name {name} is refused")
(base / "p" / "antt-project.json").write_text('{"name": "fine"}')
say(run(f"import library\nassert list(library.modules_of([{str(base)!r}])) == ['fine.A']\n", base).returncode == 0, "82 a plain name is taken")
# 159: a library where nothing can be mutated
base = Path(tempfile.mkdtemp())
(base / "Prim.core.antt").write_text(""); (base / "a.core.antt").write_text('"a" : "b"\n')
done = run(f"import library_mutants\nsys.argv = ['m', 'true', '1', '0', {str(base / 'Prim.core.antt')!r}, {str(base / 'a.core.antt')!r}]\nsys.exit(library_mutants.main())\n", base)
say(done is not None and "made no mutant" in done.stderr, "159 a library with nothing to mutate ends")
sys.exit(1 if failed else 0)
