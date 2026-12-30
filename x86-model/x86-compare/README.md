# The model against real processors

`x86-compare` runs single instructions on the processor of the machine it is on, and on the model in `../x86`, from the same states. It compares the states after them: the 16 general registers, RIP, the status flags and the direction flag, MXCSR, the low 256 bits of the vector registers, and 256 bytes of memory.

On x86-64 Linux, with a C compiler and Lean:

    python3 -B ../../.github/scripts/model_hardware.py x86

This records, compares, and then does it again with one wrong rule planted in the model, which the comparison has to find. `.github/workflows/model-hardware.yml` runs it on a hosted runner when the model or the comparison changes, and a sample of it every night; its report names the processor. `--portion K/N` compares only the forms of line number K modulo N (`--portion 3/16` is a sixteenth, with every kind of instruction in it), and `--inputs N` sets the states for each form. The parts by hand:

    cc -O2 -o record record.c
    ./record ../../rattle/compiler/backend/x86/tests/forms/src/forms.tsv 32 records
    lake build
    .lake/build/bin/x86-compare ../../rattle/compiler/backend/x86/tests/forms/src/forms.tsv records

## Which instructions

`forms.tsv` has the bytes of every instruction that the compiler's two x86-64 backends can emit, with several operands each. The Rattle crate beside it (`rattle/compiler/backend/x86/tests/forms`) writes it with the backends' own encoders. Its tests fail when the file is out of date, and when an instruction in the backends' types has no line in it. A line says `compare`, or why it isn't compared; the comparer lists those last. They are `syscall`, whose work is the kernel's, and operands for which an encoder has no bytes.

## How it runs them

`record.c` puts an instruction in a page of breakpoints and lets the kernel's return from a signal set every register. The next signal brings the state back, from the breakpoint after it, or from the fault that it raised. States come from a fixed seed: numbers at the edges, small and large ones, floats of every class, all four rounding modes. Some registers always point at the memory or at the code, so that memory operands and jumps land there.

The model asks what it leaves open: which bytes a load finds, which of several allowed behaviours the processor shows. The comparer answers loads from the memory, and tries the other answers until one of them gives the state that was recorded. If there is none, it says how the first differs. A result that the manual calls undefined is no difference: the comparer runs the model with two values for each, leaves out the bits that differ, and prints which instructions have some.

## What it does not show

- One run is one processor, from one vendor. The first line of the output names it.
- States are samples. Agreement on them proves nothing about the others.
- Single instructions in one thread. The order in which processors see each other's stores isn't tested, nor are pages, segments, or anything that needs the kernel.
- Exceptions of floating-point arithmetic stay masked, and denormal numbers count as they are, as in every Rattle program.
- The compiler's proofs use the AnTT copy of the model (`../x86/antt`). This compares the Lean one. That the two say the same is checked elsewhere, not here.
- Instructions in `asm fn`s of libraries and programs are not in the list, unless a backend emits them too.
- The routines that the compiler writes as bytes are in `routines.tsv` beside `forms.tsv`, by hand: the stack-overflow report of an unproved link (`runtime/src/overflow.rt`), the linker's stubs for far targets (`object/src/stubs.rt`), and the thread-block read of Windows, which is listed but not compared. A test in `model_hardware.py` keeps the first against its source. Other routines are written with the assembler's `Instruction`s, which `forms.tsv` has.

The ARM64 model is not compared here yet. `.github/scripts/model_hardware.py` has one entry in `MODELS` for each model, and a second one goes in beside the x86 one.
