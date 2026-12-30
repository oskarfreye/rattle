# Our A64 model against DeepMind's Arm64 model

`diff.py` makes random states and instruction words for every instruction of our model, runs each
through our model (`ours/DiffOracle.lean`) and through the Lean model in
`google-deepmind/code-verification`, folder `arm64-semantics/` (`dmoracle/DmOracle.lean`), and compares
the status, pc, NZCV, SP, x0 to x30, v0 to v31 and the 256 bytes of data that the word can reach.
Same idea as `../oracle/`, which compares with a processor; here the other side is a second formal model.

    build.sh                         # both oracles, on the build machine, no network
    run.sh OUT --count 500 --seed 3  # cases, both models, the report in OUT/report.txt
    plant.py                         # five planted wrong lines, all must be found
    diff.py list                     # the forms

## What is compared

Every one of the 112 constructors of `Instr` is run (the oracle in `../oracle/` has 22 mnemonics in 38
forms; those 38 come from its `compare.py`, which this folder reuses, and about 100 forms more are added
in `forms2.py`). The values are the edge values of `compare.py` plus: shift amounts 0, 1, 31, 32, 63, 64, 65
and larger for the shifts by a register, carries and overflows at the boundary, the sign bit, register 31 as
XZR and as SP in every field where a destination can be SP (the processor test cannot see that), the
stack pointer as the base of loads and stores, unaligned addresses, and floating-point values (zeros,
infinities, quiet and signaling NaNs, subnormals, ties, the limits of the integer conversions).

## What it found, on 207,000 cases (seed 4) and on 69,000 (seed 3)

No instruction gives a different value, flag, pc or memory in the two models. They differ only in
whether an instruction runs or stops, in three ways:

| Case | Ours | Theirs | Who is right |
|---|---|---|---|
| Logical immediate (`and`, `orr`, `eor`, `ands`) whose `immr` has bits above the element size, for example N=0, imms=39, immr=29 | runs | refuses to decode | The Arm pseudocode `DecodeBitMasks` computes `R = UInt(immr AND levels)`, so the word is valid and means the same as with `immr` cut. Theirs is narrower on purpose (`Arm64/Trusted/ISA/README.md`, "Codec Canonicalization"). Run again with `immr` cut to the element size, their model gives our result in every case (3196 of 3196 in seed 4). |
| `ldar`, `stlr` and the atomics at an address not aligned to the size | runs | stops: alignment fault | Theirs: these instructions fault on an unaligned address whatever SCTLR.A says. Ours: listed as out of scope in `../README.md`. |
| Access to an address that is unmapped or only partly mapped | reads zeros, writes where it likes | stops | A processor faults. Ours has no faults (`../README.md`); a statement about a program must say the addresses are mapped. |

All three are cases where our model does more than the hardware does, none where it does less or something else.

A fourth difference, a load or store through SP when SP is not a multiple of 16 (theirs stopped: SP alignment
fault, Linux user space sets SCTLR_EL1.SA0; ours ran), was in the first run of 25 Dec and is closed: the model
stops there now (`spFault`, `../README.md`), and the same 207,000 cases give no difference for the eight forms with
SP as base (`ldr_sp`, `str_sp`, `ldp_sp_*`, `stp_sp_*`: 1500 of 1500 each). `plant.py` has a bug `nosp` that takes the check out again.

## Limits

* The Arm manual could not be fetched while this was written (developer.arm.com answered 503 and 404),
  so the pseudocode line for `DecodeBitMasks` is confirmed from copies in other projects, not from Arm's page.
  Quote the manual before the table above goes into a public text.
* Their model knows one thread only: one processing element, sequentially consistent, no exclusive monitor
  (a store-exclusive fails when an adversarial stream says so), barriers do nothing. The comparison therefore
  says nothing about the ordering of atomic and acquire-release forms, only about their single-thread effect.
* FPSR is not compared (ours has none), and FPCR is 0 in both.
* Both models are written by people who read the same manual. Agreement of two models is not a processor;
  `../oracle/` is the comparison with a processor.
* A planted bug is found only if the random cases reach it. `fmin` of +0 and -0 was found in 1 case of 300:
  more cases for the forms with a rare edge make it likelier.

## Where their code comes from

`dmoracle/DmOracle.lean` imports their `Arm64` library and changes none of it. Their tree is fetched at a
fixed commit (`af5086ea93b3b41e989462d01991333ff78d5553`) into a volume on the build machine, built with
Lean 4.36.0 and run in a container without network. None of their code is in this folder. Their
`arm64-semantics/` is Apache-2.0 (`arm64-semantics/LICENSE`, and a notice in every file header,
"Copyright 2026 Google LLC"). The repository around it has other terms: `third_party/libsignal` is AGPL-3.0.
