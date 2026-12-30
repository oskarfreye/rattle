-- SPDX-License-Identifier: Apache-2.0
import Darwin.Placement

open Darwin.Stream Darwin.Selected A64

private def atImage (b : ByteArray) (image : Nat) (bad : Option Nat) : State :=
  let first := image + offset b
  let code := fun a =>
    if first ≤ a ∧ a + 4 ≤ first + 24 ∧ a - image + 4 ≤ b.size then
      if bad == some (a-first) then none
      else some (BitVec.ofNat 32 (Darwin.EntryLayout.field b (a-image) 4))
    else none
  { start b with pc := BitVec.ofNat 64 first, code := code }

def main (args : List String) : IO Unit := do
  if args.isEmpty then throw (IO.userError "expected at least one image")
  for file in args do
    let b ← IO.FS.readBinFile file
    unless Placement.accepts b do throw (IO.userError "bad layout")
    for image in [0, base, base + 0x820000, 2^64 - 0x40000] do
      let s := atImage b image none
      let some t := run 6 s | throw (IO.userError "run")
      unless (t.regs 27).toNat == image && t.pc.toNat == image + offset b + 24 &&
          t.regs 19 == s.regs 1 && t.regs 20 == s.regs 2 && t.regs 18 == s.regs 18 &&
          t.sp == s.sp do throw (IO.userError "registers")
      for i in List.range 6 do
        if (run 6 (atImage b image (some (4*i)))).isSome then throw (IO.userError "missing word")
    IO.println s!"PASS {file} at {offset b}, 4 placements and 24 missing-word controls"
