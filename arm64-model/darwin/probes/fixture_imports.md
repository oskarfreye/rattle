# Which calls do the file-sum words name?

The synthetic host recognizes the raw pointer words before dyld patches
them. Swap the import records for read and write without touching the
instructions or the pointer words. The old replay still reaches a write
request for 510 and LF on input `ff ff`. The names now disagree with the
modeled calls.

Use the [optimized addition image from #1029](https://github.com/rattle-foundation/rattle/pull/1029).
Check SHA-256 `cd36850b23e4f65062f47f3c6f57f8c1fe90d77435912fed351f89f054c923ac`
before running this from `arm64-model` with Lean 4.33.1.

```sh
lake build
lake env lean --run darwin/probes/fixture_imports.lean /path/to/pair_sum
```

The probe reads the image as data. It checks the original, makes the
swap in memory and requires the old replay to reach the same request.
The additional check must reject the swap. Extra file arguments run
only the import checks and their controls.

`Darwin.FixtureImports.checked_sound` relates the same file to the
initial memory and the modeled read and write requests. The fixture
has a single chain of 112 slots. Each pointer encodes its own slot
number. For nine slots we check the library ordinal, weak bit, symbol
bytes including the terminating zero, and the word in initial memory.
The names for read and write come from `Darwin.Rows`.

This check assumes the example's layout. It checks selected commands
and fields, not general Mach-O validity. It does not establish which
slot an instruction used, that the slots remain unchanged, what dyld
resolves, or how the installed library behaves. It stops at the first
write request. It does not change the compiler verdict.
