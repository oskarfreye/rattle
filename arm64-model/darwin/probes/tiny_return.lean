-- SPDX-License-Identifier: Apache-2.0
import Darwin.TinyReturn

def main (args : List String) : IO Unit := do
  let [path] := args | throw (IO.userError "expected a tiny Darwin image")
  let b ← IO.FS.readBinFile path
  unless (Darwin.TinyReturn.reachBody b).isSome do throw (IO.userError "verdict image refused")
  for i in [0x2c0,0xc01c,0xc020,0xc024,0xc028,0xc02c,0xc030,0xc034,
            0xc268,0xc26c,0xc270,0xc274,0xc278,0x10000,0x98,0x118,0x168,0x2e8,98829,0x10030,0x102f0,0x2d0,0x2d8,0x1ec] do
    if (Darwin.TinyReturn.reachBody (b.set! i (b[i]! ^^^ 0x20))).isSome then
      throw (IO.userError s!"change accepted {i}")
  IO.println "PASS selected entry through exit, 24 controls"
