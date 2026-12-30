-- SPDX-License-Identifier: Apache-2.0
import Darwin.Commands

open Darwin.Stream Darwin.Selected.Commands

private def xorOf (w : A64.Word) : Nat :=
  (w.extractLsb' 0 8 ^^^ w.extractLsb' 8 8).toNat

def main (args : List String) : IO Unit := do
  let [sumFile, xorFile] := args | throw (IO.userError "expected addition and XOR images")
  let add ← IO.FS.readBinFile sumFile
  let xorImage ← IO.FS.readBinFile xorFile
  let w := BitVec.ofNat 64 65535
  unless sumOf w == 510 && xorOf w == 0 do throw (IO.userError "wrong predictions")
  unless verify sumOf add w do throw (IO.userError "addition rejected")
  unless verify xorOf xorImage w do throw (IO.userError "XOR rejected")
  if verify sumOf xorImage w then throw (IO.userError "addition accepted on XOR image")
  if verify xorOf add w then throw (IO.userError "XOR accepted on addition image")
  IO.println "PASS addition 510 and XOR 0, both crossed checks refused"
