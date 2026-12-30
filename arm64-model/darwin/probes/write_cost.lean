-- SPDX-License-Identifier: Apache-2.0
import Darwin.WriteCost
open A64 Darwin.Stream Darwin.PositiveWrites Darwin.WriteCost

def main (args : List String) : IO Unit := do
  let [old,new] := args | throw (IO.userError "expected the two optimized file sums")
  let a ← IO.FS.readBinFile old
  let b ← IO.FS.readBinFile new
  for (w,k) in ([(9,2970),(10,3004),(65535,3043)] : List (Word × Nat)) do
    unless paired a b w k (k-1) (sumOf w) 1 do throw (IO.userError "pair")
    IO.println s!"PASS sum={sumOf w} plans={(schedules (lineBytes (sumOf w)).length).length} saved=1"
  unless !paired a b 9 2970 2969 8 1 && !paired a b 9 2970 2969 9 2 &&
    !paired b a 9 2969 2970 9 1 && !paired a b 9 2970 2970 9 1 do
    throw (IO.userError "control")
  IO.println "PASS wrong result, inflated saving, reversed images, stale count"
