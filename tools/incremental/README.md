# incremental — the compiler after an edit, built only as far as the edit reaches

`python3 tools/quick.py` builds the Rattle compiler after an edit in `rattle/compiler` or `rattle/library`, and runs
again only the steps the edit reaches. One finished compiler builds the crates of the checkout in one step; everything
is kept under a hash of the files of the checkout that the step reads, so an undone edit or a change of branch costs
nothing twice, and a kept result is not used once the files recorded for it have changed. AnTT's image is kept the
same way.

**What this makes is no fixed point, and it proves nothing.** `rattle/bootstrap.sh` stays the check before a release.
This is for working on the compiler and the library: change a function, and build and run it without the hours a full
bootstrap takes. It is part of #456 — nobody builds or proves again what is proved already.

## Running it

```
python3 tools/quick.py                             # the compiler, as a dev build
python3 tools/quick.py --run FILE.rt               # and compile and run a program with it
python3 tools/quick.py -- COMMAND [ARG...]         # and run a command, which finds the compiler in $RATTLE
python3 tools/quick.py --level O3 --run FILE.rt    # the same at O3
python3 tools/quick.py --without-prover --run ...  # the compiler with no prover, for a fault in the front end
python3 tools/quick.py --session --run FILE.rt     # kept running: each Enter builds and runs again
```

`--help` lists the rest (`--compiler`, `--with-std`, `--offline`, `--jobs`, `--store`,
`--disk-limit`, `--json`). A session judges the fit again at every build: when the compiler's sources change it changes
to the bootstrap target, so the compiler rebuilds itself; the library a command gets is refreshed after every
successful build.

## What it needs

x86-64 Linux — that is what a finished compiler runs on — and Rust the first time that AnTT has to be built. Exit
status: that of the program or command, or else 0 built, 1 failed, 2 could not start.

## How it is kept

A result is found by its key alone: a hash of the files of the checkout that the step reads (`store.py`). What the
step's tools read beside those — the Rust that builds AnTT, for one — is not in the key. `find` reads every kept file
and checks its content, so a kept result is not used once the files recorded for it have changed — it is only no longer
asked for, and when the folder grows past `--disk-limit`, what nobody asked for the longest goes first. A folder is
only ever shrunk when it carries the store's marker file, so a `--store` set to somebody else's folder is left alone.
Every build reads and hashes all of its sources again (`sources.py`), so no file time decides what is out of date. The
compiler to start from is `given.py`: one whose
`rattle --version` says it was built from changed sources is used only if `--compiler` names it; one that says nothing
is used when downloaded (the seed) or named, and the fit check says it cannot tell.

## The parts

| File | What it does |
|---|---|
| `build.py` | the command line and the build: what to run, in what order, and the store |
| `crates.py` | the `optimize` and `link` steps of `bootstrap/steps.sh`, a crate at a time |
| `sources.py` | reads and hashes the sources, and notices a file that changes mid-step |
| `store.py` | the folder of kept results, keyed by a hash of the checkout files a step reads, with a size limit |
| `given.py` | the finished compiler to start from, and what it was built from |
| `antt.py` | AnTT's image and the `antt` program, kept under a hash like every other result |
| `compare.py` | compares what `build.py` makes with a clean `bootstrap/steps.sh` build of the same sources |
| `test_incremental.py` | the unit tests, which need no compiler |