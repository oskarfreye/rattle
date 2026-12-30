-- SPDX-License-Identifier: Apache-2.0
import Darwin.Reload
import Darwin.Selected
open A64 Darwin.InlineAdd Darwin.Reload

-- Optimized addition images from before and after #997. The four steps
-- after the ADD set up this test. The reload theorem starts after them.
def main (args : List String) : IO Unit := do
  let [old,current] := args | throw (IO.userError "expected two optimized file-sum images")
  for (file,n) in [(old,1802),(current,1801)] do
    let b ← IO.FS.readBinFile file
    let some s := Darwin.Selected.bootSelected b | throw (IO.userError "boot")
    for (w,total) in ([(0,0),(0xff01,256),(0xffff,510)] : List (Word × Nat)) do
      let some t := readAdd s w | throw (IO.userError "readAdd")
      let some u := run 4 t | throw (IO.userError "store")
      let a := u.regs 10
      let some z := followReload n u a | throw (IO.userError "reload")
      unless (z.regs 9).toNat == total do throw (IO.userError "wrong result")
      if (followReload (n-1) u a).isSome then throw (IO.userError "short budget")
      let missing := { u with mem := fun i => if i == a.toNat+1 then none else u.mem i }
      if (followReload n missing a).isSome then throw (IO.userError "missing high byte")
      IO.println s!"PASS {file} sum={total} steps={n} refused=2"
