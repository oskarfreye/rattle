-- SPDX-License-Identifier: Apache-2.0
import Darwin.ReadWrite
import Darwin.Selected
open A64 Darwin.InlineAdd Darwin.ReadWrite

-- Supply the optimized file-sum images before and after #997, in order.
def main (args : List String) : IO Unit := do
  let [old,current] := args | throw (IO.userError "expected two optimized file-sum images")
  for (file,good,bad) in [(old,Layout.original,Layout.shared),(current,Layout.shared,Layout.original)] do
    let b ← IO.FS.readBinFile file
    let some s := Darwin.Selected.bootSelected b | throw (IO.userError "boot")
    for (w,total) in ([(0,0),(0xff01,256),(0xffff,510)] : List (Word × Nat)) do
      let some t := readAdd s w | throw (IO.userError "readAdd")
      let some u := Layout.readSpill good s w | throw (IO.userError "spill")
      let wrong := { good with result := good.result + 8, separate := by have := good.separate; omega }
      if (Layout.readSpill bad s w).isSome || (Layout.readSpill wrong s w).isSome then throw (IO.userError "wrong layout")
      unless (Darwin.ReadWrite.spill t).isSome == (file == old) do throw (IO.userError "pinned")
      let a := Layout.target good t
      unless (u.mem a == some (BitVec.ofNat 8 total)) && (u.mem (a+1) == some (BitVec.ofNat 8 (total / 256))) do throw (IO.userError "bytes")
      IO.println s!"PASS {file} sum={total} depth={good.depth} result={good.result} refused=2"
