-- SPDX-License-Identifier: Apache-2.0
import Darwin.Selected

open Darwin.Selected Darwin.Stream Darwin.EntryLayout Darwin.EntryStores

private def putBytes (b : ByteArray) (off : Nat) (xs : List (BitVec 8)) : ByteArray :=
  (List.range xs.length).foldl (fun out i => out.set! (off+i) (xs[i]!).toNat.toUInt8) b

def main (args : List String) : IO Unit := do
  let original :: xorFile :: extra := args | throw (IO.userError "expected addition and XOR images")
  let out ← IO.getStdout
  for file in original :: extra do
    let b ← IO.FS.readBinFile file
    let e := offset b
    unless combined b 65535 do throw (IO.userError "rejected addition")
    -- Change the entry field alone, then the immediate alone, keeping alignment.
    for changed in [b.set! 0x2c0 (b[0x2c0]! ^^^ 4), b.set! (e+4) (b[e+4]! ^^^ 128)] do
      unless header changed && !checkPrefix changed do throw (IO.userError "inconsistent entry")
    let site :: _ := sites | throw (IO.userError "no sites")
    unless field b (e+site.rel) 4 == site.word.toNat && b.size ≤ bounds b &&
        bounds b < 2^20 do throw (IO.userError "unexpected fixture layout")
    -- Synthetic model only. Pre-fill the slot despite replacing its store with NOP.
    let skip := putBytes b (e+site.rel) [0x1f,0x20,0x03,0xd5]
    let padded := skip ++ ByteArray.mk (Array.replicate (bounds b+48-skip.size) 0)
    let pre := putBytes padded (bounds b + 8*site.slot) (Darwin.EntryPath.bytes site.value)
    unless Darwin.Selected.check pre 65535 && (replayEntry pre).isNone do
      throw (IO.userError "prefilled slot")
    IO.println s!"PASS entry {e}, 510 LF, eight positive schedules, two prefix controls and one missing store"
    out.flush
  let bad ← IO.FS.readBinFile xorFile
  unless (replayEntry bad).isSome && (bootSelected bad).isSome && !combined bad 65535 do
    throw (IO.userError "XOR")
  IO.println "PASS XOR reached the read and failed the combined check"
