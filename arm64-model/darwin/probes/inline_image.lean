-- SPDX-License-Identifier: Apache-2.0
import Darwin.InlineRead
import Darwin.Selected

open A64 Darwin.Stream Darwin.Selected Darwin.InlineRead Darwin.ReadSearch
open Darwin.EntryLayout Darwin.PairSum Darwin.Write Darwin.StartupSearch

-- Require two loads at the first address and continue to the write.
private def repeated (s : State) : Option State := do
  guard (atReadRequest s)
  let e ← untilChecked (s.regs 1).toNat (atEOF (s.regs 1).toNat) 1024 (pair s 65535)
  let c ← untilChecked (s.regs 1).toNat atClose 1024 (reply e 0)
  let buf := (s.regs 1).toNat
  let a ← one buf buf (reply c 0)
  let p ← untilChecked buf (byteLoad buf) 1024 a
  guard (p.pc.toNat == base + 54716)
  let u ← one buf buf p
  seekBoundary (fun t => callAt t writeTarget) 7136 u

def main (args : List String) : IO Unit := do
  let [path] := args | throw (IO.userError "expected the optimized file-sum image")
  let b ← IO.FS.readBinFile path
  unless b.size == 231728 && offset b == 0xdc10 && field b 54708 4 == 0xd280002b do
    throw (IO.userError "unexpected image layout or index instruction")
  let some s := bootSelected b | throw (IO.userError "startup failed")
  for w in ([0, 0xff01, 0xffff] : List Word) do
    unless (sumRequest s w).isSome do throw (IO.userError s!"sum request failed for {w}")

  -- The sum crosses both decimal width boundaries. A search with fuel
  -- equal to the step count cannot inspect the final request yet.
  for (w,k) in ([(9,2970),(10,3004),(99,3004),(100,3043)] : List (Word × Nat)) do
    unless (countedRequest s w k).isSome && (countedRequest s w (k-1)).isNone &&
        (countedRequest s w (k+1)).isNone do
      throw (IO.userError s!"wrong step count for {w}")
  IO.println "PASS exact steps to the first write"

  -- MOVZ X11, #1 becomes MOVZ X11, #0. The second load now repeats
  -- the first. For ff ff the requested line still says 510.
  let some t := bootSelected (b.set! 54708 0x0b) | throw (IO.userError "control startup failed")
  let some out := repeated t | throw (IO.userError "control missed the write")
  unless checkLine out 510 do throw (IO.userError "control changed the answer")
  if (consume (t.regs 1).toNat (pair t 65535)).isSome then
    throw (IO.userError "accepted a repeated address")
  IO.println "PASS inlined file sum and repeated-address control"
