-- SPDX-License-Identifier: Apache-2.0
import Darwin.Commands

open Darwin.Selected Darwin.Selected.Commands
def main (args : List String) : IO Unit := do
  if args.isEmpty then throw (IO.userError "expected at least one addition image")
  for f in args do
    let b ← IO.FS.readBinFile f
    unless header b && validate b do throw (IO.userError "original")
    for p in [12,16,20,0x6c,0x70,0x80,0x88,0x90,0x98,0xa4,0xa8,0x2a4] do
      let bad := b.set! p (b[p]! ^^^ 1)
      unless header bad && !validate bad do throw (IO.userError s!"field {p}")
    -- The previous command consumes the LC_MAIN bytes, despite an unchanged field.
    let hidden := b.set! 0x2a4 48
    let duplicate := (List.range 4).foldl (fun a i => a.set! (0x288+i) b[0x2b8+i]!) b
    let otherText := (List.range 16).foldl (fun a i => a.set! (0x108+i) b[0x70+i]!) b
    -- The enlarged final command still ends at the declared end, inside the code.
    let extended := (b.set! 21 0xd2).set! 0x30d 0xd0
    let shortSegment := b.set! 0x308 25
    -- The declared end is 0xc018, after main but before either entry.
    let pastMain := (b.set! 21 0xbf).set! 0x30d 0xbd
    let truncated := b.extract 0 0x2bfff
    let thread := b.set! 0x288 5
    let suffix := otherText.set! 0x117 1
    for bad in [hidden, hidden.set! 16 13, duplicate, otherText, suffix, extended, shortSegment,
        pastMain, truncated, thread, b.set! 0x7f 1] do
      unless header bad && !validate bad do throw (IO.userError "command membership")
    IO.println s!"PASS {f} {offset b} 23 controls"
    unless checked b 65535 do throw (IO.userError "combined")
    IO.println s!"PASS {offset b} combined"
