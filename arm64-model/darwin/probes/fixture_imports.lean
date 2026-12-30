-- SPDX-License-Identifier: Apache-2.0
import Darwin.FixtureImports

open Darwin.FixtureImports Darwin.Selected Darwin.InlineRead Darwin.EntryLayout

private def swap (b : ByteArray) (p len : Nat) : ByteArray :=
  (List.range len).foldl (fun x i =>
    (x.set! (p+i) b[p+len+i]!).set! (p+len+i) b[p+i]!) b

-- Exchange only the four-byte import records for read and write.
private def switched (b : ByteArray) := swap b (imports b+8) 4

private def controls (b : ByteArray) : IO Unit := do
  unless validateImports b do throw (IO.userError "unexpected fixture imports")
  let w := targetName b 2
  for (label,bad) in [
      ("pointers",swap b (dataOff b+16) 8), ("imports",switched b),
      ("weak",b.set! (imports b+9) (b[imports b+9]! ||| 1)),
      ("library",b.set! 0x2e8 0), ("terminator",b.set! (w+5) 65),
      ("link",b.set! (dataOff b+14) 0), ("page",b.set! (fix b+74) 8),
      ("signal",b.set! (targetName b 94) 0), ("format",b.set! (fix b+20) 2),
      ("short",b.extract 0 (stop b-1))] do
    if bad == b || validateImports bad then throw (IO.userError label)
  IO.println "PASS import table controls"

def main (args : List String) : IO Unit := do
  let path :: rest := args | throw (IO.userError "expected the optimized addition image")
  let b ← IO.FS.readBinFile path
  unless offset b == 0xdc10 do throw (IO.userError "unexpected entry")
  controls b
  unless (Darwin.FixtureImports.checked b 65535).isSome do throw (IO.userError "original")
  let other := switched b
  let some s := bootSelected other | throw (IO.userError "control startup")
  unless (sumRequest s 65535).isSome do throw (IO.userError "control missed 510")
  if (Darwin.FixtureImports.checked other 65535).isSome then
    throw (IO.userError "accepted swapped import records")
  IO.println "PASS same request for 510, different import names"
  for file in rest do controls (← IO.FS.readBinFile file)
