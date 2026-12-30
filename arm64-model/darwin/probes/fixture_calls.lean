-- SPDX-License-Identifier: Apache-2.0
import Darwin.FixtureCalls
open A64 Darwin.Stream Darwin.EntryLayout Darwin.FixtureCalls Darwin.PositiveWrites Darwin.WriteSearch

def main (args : List String) : IO Unit := do
  let [file] := args | throw (IO.userError "expected the optimized addition image")
  let b ← IO.FS.readBinFile file
  unless b.size == 231728 && field b 56896 4 == 0xd2800010 && field b 0x31000 8 == 0 do
    throw (IO.userError "unexpected fixture layout")
  for w in ([0,0xff00,0x01ff,65535] : List Word) do
    let some t := track b w | throw (IO.userError "track")
    unless allPlans b w t do throw (IO.userError "plan")
    IO.println s!"PASS sum={sumOf w} plans={(schedules (lineBytes (sumOf w)).length).length}"
  let copy := (List.range 8).foldl (fun x j => x.set! (0x31000+j) b[0x30000+j]!) b
  let altered := copy.set! (56908-10) 130
  unless field altered (56908-12) 4 == 0xd2820010 do throw (IO.userError "exit MOVZ")
  let some s := track altered 65535 | throw (IO.userError "before exit")
  unless (observedDynamic [4] s).isSome && (finishVia altered [4] s).isNone do throw (IO.userError "exit slot")
  IO.println "PASS displaced exit pointer refused despite same modeled exit"
