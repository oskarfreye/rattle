-- SPDX-License-Identifier: Apache-2.0
import Darwin.ShortRead
import Darwin.Selected
open A64 Darwin.Stream Darwin.StartupSearch Darwin.Selected Darwin.ShortRead

def probe (bytes : ByteArray) : IO Unit := do
  let some s := bootSelected bytes | throw (IO.userError "boot")
  for (a,b) in ([(8,1),(9,1),(0,0),(0,255),(255,255)] : List (BitVec 8 × BitVec 8)) do
    let some t := splitInput s a b | throw (IO.userError "split")
    let sum := a.toNat+b.toNat
    if checkLine t ((sum+1)%511) then throw (IO.userError "false result")
    IO.println s!"PASS split {a.toNat} {b.toNat} sum={sum}"
  let some e := seekBoundary (nextRead s) 4096 (oneByte s 8) | throw (IO.userError "second read")
  let last := (e.regs 1).toNat + 6
  let missing := { e with mem := fun i => if i == last then none else e.mem i }
  let stale := { e with regs := fun i => if i.val == 2 then 8 else e.regs i }
  if nextRead s missing || nextRead s stale then throw (IO.userError "second read guard")
  IO.println "PASS missing last byte and stale capacity refused"

def main (args : List String) : IO Unit := do
  let [old,current] := args | throw (IO.userError "expected two optimized file sums")
  for f in [old,current] do
    IO.println f
    probe (← IO.FS.readBinFile f)
