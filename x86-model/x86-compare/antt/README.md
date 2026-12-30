# The comparison with the AnTT copy of the model

The compiler's proofs read the model in AnTT (`../../x86/antt`, pinned by `rattle/compiler/backend/refinement/model/source/model.lock`),
not the one in Lean that `../X86Compare` compares. `../../x86/antt/README.md` says that no check shows the two to mean the same. This
replays what the processor did, from the same recording, on the AnTT copy.

`X86Compare/Run.antt` is `../X86Compare/Run.lean` and the verdict of `Compare.lean` in AnTT: one instruction cycle of the model from a
recorded state, its open questions answered as a process with one thread sees it (a script, zero once it is used up), and the state after
it compared on the 16 registers, RIP, the status flags, MXCSR, the low 256 bits of the vector registers and 256 bytes of memory. A bit
that the model leaves open is one where its run with every undefined result zero differs from its run with every one set. Each recorded
run is one theorem in `X86Compare/Cases.antt` that is proved by `refl`, so the kernel computes it: the model runs inside the checker.

    # on x86-64 Linux, in the folder x86-model/x86-compare (see ../README.md for the recording)
    ./record FORMS INPUTS records
    python3 -I antt/tools/gen_cases.py FORMS records antt/X86Compare/Cases.antt --inputs 0,1,2,3,4,5,6,7 --lines 0:400 [--amd]
    (cd antt && antt check --step-limit 200000000 -j 12 X86Compare)

`--lines A:B` is a portion (a case file for all of them is over 100 MB), `--amd` runs the model as the AMD chips that it describes. The
mounts in `antt-project.json` expect `../../antt.lib` to be AnTT's `lib`, as `../../env.sh` makes it.

## Kept in the tree, and CI

`sample.tsv` keeps 200 recorded runs (about 750 KB): one of each group of forms, the runs that caught a planted rule, and random ones from a
fixed seed. `tools/sample.py` writes it from a recording (`--seed 1 --count 200 --must FILE`, the lines of FILE being `LINE INPUT`), and
`tools/gen_cases.py --sample sample.tsv OUT --amd` turns it into theorems. `tools/replay.py` does the whole check in a copy of `x86-model`,
and `.github/workflows/model-antt.yml` runs it on every change of the model: the runs must be proved, the same runs with a result bit turned
must all be refused, and each wrong rule in `PLANTS` (a shift by zero that sets the flags, a 32-bit write that keeps the upper half) must be
refused by some run. After the build of antt it takes under a minute. To keep fewer runs, lower `--count`.
