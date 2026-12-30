# Checking one Darwin file sum

A program opens `pair.bin`, reads two unsigned bytes, prints their sum followed
by LF and requests exit zero. For example, ff ff should print the four bytes
35 31 30 0a (hex). The checker accepts writes of one, two and one byte for this
line. Replacing addition by XOR produces 30 0a instead. The probe requires
the altered image to reach that write before it counts rejection as a success.

## What the entry code does

The checker compares the first six instructions at 0xc314 before replay.
`Darwin.Startup.file_sum_entry` proves that they recover the image base
in X27, copy X1 and X2 into X19 and X20, preserve X18, SP, memory and
code, and advance PC by 24 bytes. Each accepted verdict includes this
result. The probe also changes the first byte and checks rejection.

The same proof handles offset 0x9005c in the
[stage-a compiler](https://github.com/rattle-foundation/rattle/actions/runs/52203401828).
The two images use different immediates. The theorem assumes the six
specified words are loaded at entry. It makes no claim about the rest
of the compiler.

[Apple’s ARM64 ABI](https://developer.apple.com/documentation/xcode/writing-arm64-code-for-apple-platforms) reserves X18 and requires 16-byte stack alignment. [Apple's published dyld implementation](https://github.com/apple-oss-distributions/dyld/blob/fd8d0c4d52320ebf64db34f3cb280310d905c5ae/dyld/dyldMain.cpp#L1454-L1464) calls the prepared entry with argc, argv, envp and apple on the ordinary path. Treat this as implementation evidence. The installed dyld revision was not established. The prefix needs X1 and X2, independently of W0 or X3. Later code needs each vector readable through a null pointer and each pointed-to string readable through a zero byte. These remain assumptions for a future proof of the walks.

## What a successful verdict means

`Darwin.Stream.verdict_sound` proves an implication for each image, input
word and list of write counts accepted by `verdict`. The low two bytes of the
word supply the file contents. `Evidence` connects the startup trace to a
modeled read returning two bytes. Both survive the EOF and close sequence.
At the first read, the checker verifies that all eight requested bytes
and the four bytes of a synthetic private errno cell at 0x230000000
are present. It checks stack alignment, a 4096-byte stack allowance and
that the destination lies between SP and the cell. The accepted trace
includes `ReadRequires` and `ReadReturn` for this call. These assumptions
describe a particular synthetic environment. Mapping in the model does
not establish OS permissions or an actual stack bound.
The model executes fewer than 7,000 further instructions to reach a write
request for the unique decimal sum in 0 through 510. Every write checks stack alignment, nonwrapping stack arithmetic
for a 4096-byte allowance, and a nonwrapping buffer with the requested
bytes present. Each positive write acknowledges a prefix. The exit
request checks stack alignment again. The counts cover the line and the final state requests
exit zero. A normal return status of zero depends on the exit service contract.

`false_claim_refused` rules out a different number at an accepted write.
`refused_at_output` rules out all write schedules when the observed line
fails the sum check. Neither theorem guarantees acceptance for every input.
The probe evaluates particular cases using Lean's runtime. The kernel checks
the implication independently of those evaluations.

## Reproduce the example

Use Lean 4.33.1. The probe reads two linked images as data. From
`arm64-model` run

```sh
lake build
lake env lean --run darwin/probes/file_sum.lean good.bin mutant.bin
```

### Build the compiler and libraries from public inputs

On x86-64 Linux use the [Preview 4 Linux kit](https://github.com/rattle-foundation/rattle/releases/tag/v0.1.0-preview.4)
(`rattle-x86_64-linux.tar.xz`, SHA-256
`28c8ecdd1abdf68c17d87b962b176458b3c00cf6e19b6eb7bab692b1baa77ef8`).
Set `kit` to the absolute path of the extracted directory containing
`rattle` and `antt`. Preview 4 builds the Linux compiler from
[#717](https://github.com/rattle-foundation/rattle/pull/717).
That compiler supplies the Mac target. This is a trusted bootstrap for
reproducing the example. Both links use `--unproved`.

Use Bash, Git, GNU tools, Python 3 and Rust nightly-2026-08-15 with
the x86_64-unknown-linux-musl target. Start at the repository root with
the commit below available locally. The Cargo build runs offline.
If necessary, first cache the dependencies with
`cargo fetch --locked --manifest-path ../antt/Cargo.toml` after the
`cd` below.

```bash
set -euo pipefail
export RATTLE_COMMIT=9c4bdb2a9d4b169de7461d7a6522485fc3a4d9fa
scratch=$(mktemp -d /tmp/file-sum.XXXXXXXX)
git archive "$RATTLE_COMMIT" rattle antt x86-model | tar -x -C "$scratch"
cd "$scratch/rattle"
export PATH="$kit:$PATH"
unset RUN_UNDER RATTLE_VERSION
source bootstrap/steps.sh
generate_sources
mkdir build/stage2
for crate in $(crates compiler/cli/rattle); do
  for phase in interface codegen-interface object; do
    source_step "$kit/rattle" build/stage2 "$crate" "$phase"
  done
done
write_shims "$kit/rattle" build/stage2
step "$kit/rattle" build/stage2 rattle imports build/stage2/*.object
build_image
link "$kit/rattle" build/stage2 rattle --image "$image"
compiler=$PWD/build/stage2/rattle
libs=$(mktemp -d "$PWD/build/fixture.XXXXXXXX")
python3 -B - "$compiler" "$libs" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, "bootstrap/macos")
import build_rattle as br
br.compile_graph(Path(sys.argv[1]), "library/std", Path(sys.argv[2]), jobs=2)
PY
cd "$libs"
mkdir src
```

### Compile the example

Continue in this shell with the source and link commands below.
Compare the two linked image hashes, since the Linux compiler itself
can differ across builds.

The original fixture used a Linux compiler with SHA-256
`c5c8a734a27e2d78da1975420caf16b7778c1bac64583ed88d7c2dafadaecb6f`
and its matching arm64-macos library artifacts. I ran the build in three
separate shells, for compiler objects, the linked compiler and the
example with its libraries. The harness supplied the #717 commit in
`RATTLE_COMMIT` to each shell. Both linked examples matched the hashes
below. I checked the combined Bash block above for syntax only.

Save the following as `src/main.rt`.

```rust
// SPDX-License-Identifier: Apache-2.0
use std::fs;
use std::process::ExitCode;

fn sum(a: u8, b: u8) -> u16 {
    (a as u16) + (b as u16)
}

#[unconfined]
fn main() -> ExitCode {
    let Ok(bytes) = fs::read("pair.bin") else { return ExitCode::from(2); };
    if bytes.len() != 2 { return ExitCode::from(3); }
    let total = sum(bytes[0], bytes[1]);
    println!("{total}");
    ExitCode::from(0)
}
```

With Bash, set `compiler` to the compiler path and `libs` to the directory
with matching target artifacts. Repeat after changing the single addition
in `sum` to bitwise XOR and saving the first output separately.

```bash
args=(--target arm64-macos --library-crates core,os,access,heap,global,alloc,std --crate-name pair_sum)
deps=()
mirs=()
for n in core os global access alloc heap std; do
  deps+=(--interface "$libs/$n.interface" --codegen-interface "$libs/$n.rtc")
  mirs+=("$libs/$n.mir")
done
"$compiler" mir "${args[@]}" --output pair_sum.mir "${deps[@]}" src/main.rt
"$compiler" arm64-link --unproved "${args[@]}" --output pair_sum "${mirs[@]}" pair_sum.mir
```

Compare the SHA-256 of each linked `pair_sum` before using the probe.

| Operation | Probe input | SHA-256 |
| --- | --- | --- |
| Addition | good.bin | `a2418800b6c75c3bc1728bbab0edb35382a0efb817b25e79ba39bd6d7e861081` |
| XOR | mutant.bin | `dc55255e0117fa4f7a8dbc01081f0e37fa5d39bbdda3dacb757319a6ce2d132c` |

## Limits

The images and compiler are external inputs. Other builds can change the
layout. This example fixes entry offset 0xc314, the code interval, raw import
targets, one argument, an empty environment and synthetic addresses. It
simulates mappings, signal setup, open, metadata, read, EOF, close and write
responses. Calls assume the modeled register effects. Instruction fetch
is separate from data memory, and unmapped data reads can yield zero.

The result depends on the A64 semantics and those assumptions. It leaves
the loader, signatures, symbol resolution, actual delivery of output,
library failures, faults and concurrency outside the claim. Linking used
`--unproved`. Source correspondence and compiler correctness remain open.

## Searching for the next call

`Darwin.StartupSearch.verdictBySearch` keeps the prefix check and the
ordered list of six startup calls. It ignores the recorded counts.
Each segment must reach a missing instruction in fewer than 32,768
steps, and that state must match the expected call. The last segment
must reach the checked read request. A wrong call, an undecodable
instruction or exhaustion of the budget rejects the run.

`search_spec` characterizes the accepted startup paths in both directions.
`preserves_boot` shows that the old counts fit the budget and that every
previously accepted startup reaches exactly the same state under search.
For such startups, `same_after_boot` preserves both successes and failures
for every input word and write plan.

`search_sound` covers newly accepted runs too. Both verdicts use the
same proof from the read request through the exit request. Only the
relation describing how the program reached the first read differs.
The model still fixes the image layout, import targets, host replies
and the counts in the read and write sequences.

Run the additional probe from `arm64-model` after checking the addition
image hash above.

```sh
lake env lean --run darwin/probes/startup_search.lean good.bin
```

The probe moves the seventh instruction into padding in a copy of the
image in memory. Branching there and back adds two steps. The original
schedule fails on this copy. Search accepts both images with the same
split write for 510 and the same exit status request. A changed prefix
and an infinite loop both fail. The probe only interprets bytes in the
model. It does not load or execute the modified image on the host.

## Searching from the read to the first write

`Darwin.ReadSearch.replay` uses the startup search and then replaces
the fixed intervals of 268, 221 and 136 instructions. It looks for
the second read, the close and the buffer address in X0. Each search
must succeed in fewer than 1,024 instructions. The model returns two
bytes on the first read, then zero on the next read and the close.
The guards check the same request fields as `feed`. They do not model
errors or establish every ABI precondition for those calls.

The address can appear in X0 before the old handoff. The two input
bytes are protected up to that first match. The proof retains the
remaining run to the old handoff, at most 136 instructions. Adding
that allowance to the old write search gives a strict bound of 7,136
steps from the match to the write request. The counts after each
write reply still depend on this build.

`preserves_search` and `preserves_original` preserve the exact final
state of every previous success. Some former failures can succeed.
For all accepted runs, `replay_sound` includes the checked line,
the partial writes and the exit request. It shares the read and
output obligations with the original proof through `TraceFor`.
The image layout and host assumptions above still apply.

With the two files verified above, run from `arm64-model` after
`lake build`.

```sh
lake env lean --run darwin/probes/read_search.lean good.bin mutant.bin
```

The probe moves two instructions into padding in a copy of the
addition image. The original read schedule fails on the copy.
Both images pass the search for the line 510 and LF. The XOR image
reaches the line for 0 instead. Separate synthetic states exercise
the buffer guard, an early address match and a wrong file descriptor.
All checks run in the model.

### Inlined byte loads after close

Some optimized file-sum images load the bytes directly after close.
`Darwin.InlineRead.output_sound` takes a supplied state and
follows the two-byte reply, EOF, close and two executed byte loads to
the first write call. The loads must address the start of the buffer
and the next byte in that order. Each writes the zero-extended byte
to a register other than XZR. The search checks that the two input
bytes survive through the second load.

This is a separate path from the X0 handoff in `Darwin.ReadSearch`.
The caller of `toOutput` must establish the first read request
separately. For the file sum, `sumRequest` checks that request and
the line requested at the first write. Its soundness theorem includes
the modeled two-byte read return. It says nothing about the path to
the first read, completion of the write, or exit. A missing witness
within the search bounds rejects the replay.

From `arm64-model`, run the instruction probe with

```sh
lake env lean --run darwin/probes/inline_read.lean
```

### Replaying the inlined loads on an optimized image

Use the Linux compiler and checkout from the build above. Start in a
fresh directory with the addition source above saved as `main.rt`.
The command below uses the library sources from that checkout.

```bash
lib="$scratch/rattle/library"
"$compiler" build --unproved --target arm64-macos -O3 --whole-program --no-fallback \
  --threads 1 --crate-name pair_sum --output pair_sum \
  --library-crates core,os,global,access,alloc,heap,std \
  "core=$lib/core/src/lib.rt" "os=$lib/os/src/lib.rt,core" \
  "global=$lib/global/src/lib.rt,core" "access=$lib/access/src/lib.rt,core,os" \
  "alloc=$lib/alloc/src/lib.rt,core,global" "heap=$lib/heap/src/lib.rt,core,os,access,alloc" \
  "std=$lib/std/src/lib.rt,core,os,access,heap,global,alloc" \
  pair_sum=main.rt,core,os,std
sha256sum pair_sum
```

Check for SHA-256
`cd36850b23e4f65062f47f3c6f57f8c1fe90d77435912fed351f89f054c923ac`.
After `lake build`, run from `arm64-model` with the path to that file.

```sh
lake env lean --run darwin/probes/inline_image.lean /path/to/pair_sum
```

The probe reads the image as data. It checks the first write request
for the byte pairs `00 00`, `01 ff` and `ff ff` in file order. In a copy,
it changes the index for the second load from one to zero. With two
equal bytes the repeated load still leads to a request for `510` and LF.
The probe requires that result and checks that `consume` rejects the copy.

This uses `bootSelected` and the synthetic startup replies. The entry
is at file offset `0xdc10`. The model fetches instructions only in
`[0xc000, 0x2c000)`, a subset of this image's text segment. The probe
does not validate the full load commands, prove the compiler correct
or check what happens after the first write request.

## Checking the return from an interrupted write

After the first byte of 510 and LF, let the next write report EINTR.
Does the retry come from the wide [error return](WRITE.md), with the
whole table in place? Replaying just errno 4 cannot tell whether the
entry for 107 agrees with the file.

`Darwin.Interrupted.checkedRetry` adds a check at the return from the
errno accessor. It compares the 268 bytes as fetched words and checks
the 216 table bytes separately in data memory. It also requires the
errno cell and saved pair to be present. The model reads zero for an
absent byte, so comparing loaded values alone would miss some gaps.
`Darwin.Write.Wide.checkReturn_present` proves that acceptance implies
presence at all 16 frame offsets and all four errno offsets. The ordinary
Lean build checks this implication without running the image probe.

`checkedRetry_sound` gives the same retry state as `retry` and splits
the trace at the return to the caller. The twelve instructions leave
code and memory unchanged and return −4. They count against the same
2048-step search. The modeled writer and accessor still supply the
replies. Memory preservation starts after the accessor. Neither actual
delivery nor the host behavior is proved.

More generally, for errno below 2^31, `Darwin.Write.Wide.checkReturn_sound`
gives −4 exactly for errno 4. The signed result lies between −4095 and
−1 exactly for errno 1 through 3071. Above the table the wide code adds
1024 before negating. At 3072 this already gives −4096.

After `lake build`, run from `arm64-model` with the addition image above.

```sh
lake env lean --run darwin/probes/checked_retry.lean good.bin
```

Both replays should accept the original and reject a change to the
entry for EINTR. Changing only the high byte for errno 107 leaves the
ordinary retry intact. The additional check must reject it.

## Searching after each write

`Darwin.WriteSearch.replay` replaces the remaining intervals of 331
and 1,284 instructions. After each scripted positive write reply, the
model must reach a missing instruction in fewer than 2,048 steps. At
that point it checks the next write against the remaining bytes, or
checks for an exit request with status zero when the line is complete.
A missing instruction at the wrong address fails the check.

`preserves_read` keeps the exact final state of each previous success.
`replay_sound` uses the same startup, read and sum argument with
`DynamicCompleted` for the final writes and exit. This checks the
requests under the given replies. Actual delivery, host errors, loading
and the relation to the source program remain outside this result.

A partial write leaves a second question. Does the next request contain
the entire remaining line, even if the reply only accepts its first byte?
`replay_requests` proves this for every successful replay. After any strict
prefix of the reply list, `follow` uses just those replies to find the next
state. The request there has exactly the original line with the acknowledged
bytes removed. The remaining replies take that same state to the original
final state. This strengthens the statement about requests under the same
scripted replies. It adds no guarantee about delivery.

With the two images verified above, run from `arm64-model` after
`lake build`.

```sh
lake env lean --run darwin/probes/write_search.lean good.bin mutant.bin
```

The probe moves one instruction on the return from a write into
padding. Each return now takes two more steps. The fixed counts fail
on that copy. Both addition images must pass three reply schedules
and reject six others. The XOR control reaches 0 instead of 510.
After the first byte of 510 and LF, the probe changes only the LF in
the second request. The next reply would acknowledge just one byte.
The checker must reject the change on both images.
A synthetic writer restores the LF before the next request. The tail
then passes, but the checker must still reject the earlier request with
the wrong LF. Checking just the acknowledged bytes would miss this.
All runs interpret bytes in the model.

## Every positive write schedule

For a four-byte line there are eight ways to acknowledge all the bytes
with positive counts. Three examples can miss a bug. A program that
fails on a reply of three passes the schedules `[4]`, `[1,2,1]` and
`[1,1,1,1]`. It fails on `[3,1]` and `[1,3]`.

`Darwin.WriteSearch.allPositive` searches up to the first write once.
It takes the line length from the expected sum, then tries every ordered
list of positive counts adding up to that length. The longest line has
four bytes, including LF. `allPositive_iff` proves this check succeeds
exactly when replay succeeds for every such list. By `allPositive_sound`,
each list then has a trace with the full remaining request at every
write and its own final state. The host still uses the same modeled
reply function. Zero returns, errors and other host effects are outside
this claim.

Run with the same images as above.

```sh
lake env lean --run darwin/probes/positive_writes.lean good.bin mutant.bin
```

The probe checks both addition layouts and rejects the XOR image.
It also changes the return path in the model to step onto a zero
instruction word when the reply is three. It checks which two schedules
fail and that the combined check rejects this image.

## From the entry stores through main to the printed sum

The same image can pass the layout and every positive write schedule
without executing one of the six expected stores. In the raw model,
replace the first store with a NOP and prefill that slot. The bytes
at main and the printed sum still agree.

`Darwin.ThroughMain.check` requires both the fixed file sum store replay
and the positive write check. The theorem `Darwin.ThroughMain.sound`
connects them. The first mapping and signal requests in the startup
search must be the ones in the entry replay. After the signal reply
the path to the next allocation goes through the observed main state.
Its first eight instructions are charged against the same search limit.
Each positive schedule then has a trace from entry through that read
and the exact write requests to the final state.

This uses the fixed file sum layout and the same scripted replies.
The frame condition covers the six individual stores. There is no
claim about all intervening writes, the loader, other host responses
or the source of the bytes. The two checks still run separately.

```sh
lake env lean --run darwin/probes/through_main.lean good.bin mutant.bin
```

The probe uses two bytes of value 255. It also checks the opposite
case, where the XOR image passes entry but fails the sum. The prefilled
image is a model input only.

## Selecting the entry from the file

The original file sum starts at file offset `0xc314`. A second baseline
build of the same source starts at `0xc374`. The fixed replay checks
the original layout. To try either image without selecting the offset
by hand, use the following command after `lake build`. Additional addition
images are optional arguments after the first two paths.

```sh
lake env lean --run darwin/probes/selected.lean good.bin mutant.bin
```

`Darwin.Selected.combined_sound` is about one byte array, input word
and positive write schedule. Acceptance checks the entry field at the
example's fixed load-command position against the two immediate loads
that form the offset. The trace begins at that entry. It includes the
six stores, the preservation of other bytes at each store, the copied
bytes at main and the suffix requests through the final exit request.
Search still charges the first six instructions to the budget for the
first mapping and the eight steps into main to the next allocation.

The model assumes the same mapping and host replies as before. It keeps
the code window, command positions, destination at `0xc000`, store sites
relative to entry and two observed first words at main. It does not
parse arbitrary Mach-O files or establish their behavior under a loader.
The probe reads images as data. It checks input 255 and 255, two
inconsistent entry encodings and a synthetic missing store with its
result already in model memory. Only the original addition and XOR
fixtures are required.

### Moving the first six instructions

```
lake env lean --run darwin/probes/placement.lean good.bin mutant.bin
```

For an image passing the command, header and prefix checks below,
`Darwin.Selected.Placement.entry_bytes` relates each of the six
instruction fetches to four in-bounds file bytes in little-endian order.
`placed_registers` allows a different base address. Assume that execution
starts at that base plus the entry offset, that the same six words are
mapped there and that the next PC fits in 64 bits. Six modeled steps
then put the new base in X27, copy X1 and X2 into X19 and X20, preserve
X18, SP, memory and code, and advance PC by 24.

The probe models four placements per file and removes each word in turn.
It reads the files as data. The model does not say that macOS can map
these addresses, load the image or run the rest of it there. The full
file-sum replay still uses the preferred base.

### Checking the load-command boundaries

```
lake env lean --run darwin/probes/commands.lean good.bin
```

`Darwin.Selected.Commands.checked_sound` adds a walk over the same
bytes. Starting after the 32-byte header, the walk consumes exactly
`ncmds` aligned command lengths and ends at the declared end of the
commands, within the space before the code. Each segment command
has room for its header. The walk checks this example's positions, a single LC_MAIN,
no LC_UNIXTHREAD and one segment named `__TEXT`. The name must have
zero padding. Any other segment starting with those six bytes and NUL
counts as a duplicate even if later bytes differ. The preferred virtual address,
file offset, size and initial protection agree with the modeled code
window. The PC agrees with the entry offset in that mapping.

The check leaves the actual load, slide and initial process state as
assumptions. It does not validate every command, rule out overlapping
segments or predict whether the system would accept a file. The probe
treats the images as data. Its controls include a preceding command
that covers the entry field, a second LC_MAIN, a second __TEXT, a short
segment header and a final command extending into the code window.
The probe runs the combined check on each original image at input
65535. Acceptance of other inputs is not assumed.

### Checking a prediction against the image

```
lake env lean --run darwin/probes/value.lean good.bin mutant.bin
```

On the input bytes 255 and 255, addition predicts `510\n` and bitwise
XOR predicts `0\n`. The probe checks each image against its prediction,
then swaps the predictions. Both swapped checks must fail. It reads the
files as data and uses the same scripted host model for both operations.

`Darwin.Selected.Commands.verify_sound` takes a function from the input
word to the expected natural number. A successful check bounds the
result by 510 and gives a modeled trace for every positive split of
the output line. The original `checked_sound` specializes this to addition.
By `one_result`, two successful checks on the same bytes and input must
agree on the value at that input. A passing check on 0 and 0 cannot
distinguish addition from XOR. None of these checks establishes which
source generated the image or how it behaves on other inputs.
