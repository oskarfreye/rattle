# Red-zone check for Windows

Windows has no red zone: an exception that is dispatched, a debugger that breaks in or a user-mode APC may overwrite the bytes below `rsp` at any time, so code must not keep a value there, not even for one instruction. This check finds code that does. It runs in about 20 seconds.

| Part | What it does |
|---|---|
| `dll/tracer.rs` | A small DLL. `trace` sets the trap flag and calls a function, so that a vectored handler runs after every instruction; the handler overwrites the 128 bytes below the interrupted `rsp`, as Windows may. It also holds the planted faults: functions that store a word below `rsp` and read it back (`trace_leaky`, `leaky_spin`). |
| `src/step.rt` | Calls many functions (8 arguments, 4-word results, recursion) under single steps, and compares the result with a run without them. Then runs the planted fault, which has to go wrong. |
| `src/overwrite.rt`, `inject.rs` | The same functions on four threads, while a second process suspends each thread, overwrites the 128 bytes below its `rsp` and resumes it. With the argument `leaky` the threads run the planted fault, which has to give wrong results. |

Both code generators are tested: every program is built with `--baseline` and with `-O3`. The planted faults are the proof that the check can fail: a program that keeps anything below `rsp` is reported `WRONG` or `crashed`, as the compiler of preview 2 was (the baseline programs crashed in 6 of 6 runs).

## Run it

On Windows x86-64, with `rustc` for `x86_64-pc-windows-msvc` and the Rattle package for Windows unpacked:

    check.cmd C:\path\to\rattle-x86_64-windows

It builds the DLL and the programs, runs them, and compares what they print with `expected.txt` (`SAME as expected.txt`, exit code 0). `rattle/tests/windows/check_red_zone.py EXE` is the other half: it reads a program back and looks for instructions that use `[rsp - offset]`.

## What it does not cover

Special user APCs and real exception dispatch were tried as well: on Windows Server 2025 (build 26100) they put their own frames at least 3,392 bytes below `rsp`, so they did not hit the code of preview 2. The check overwrites the bytes itself, which the Windows ABI allows. An older Windows was not tried.
