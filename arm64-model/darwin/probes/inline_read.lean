-- SPDX-License-Identifier: Apache-2.0
import Darwin.InlineAdd
import Darwin.ReadAdd
import Darwin.ReadWrite
open A64 Darwin.InlineRead

-- From the optimized Mac file-sum image built at 631d6848a0, file offset 54720.
-- The 16 executed instructions after the second load, then ADD. Leave
-- the six skipped words unmapped so a wrong branch cannot fall through.
private def fragment (copy add : BitVec 32) (lo hi : Word) : State :=
  let words : List (BitVec 32) :=
    [copy,0xd2900000,0xf2a00000,0x8b000360,0xaa0003f6,0xd3401e80,0xaa0003f4,
     0xd3401ea0,0xaa0003f5,0xaa2003e0,0xd3403c00,0xaa0003f1,0xaa1103e1,
     0xeb11029f,0x540000e9]
  { pc := 0, sp := 0, mem := fun _ => none,
    regs := fun i => if i.val == 20 then lo else if i.val == 9 then hi else 0,
    code := fun a => if a == 84 then some 0xaa1503e1 else if a == 88 then some add
      else if a % 4 == 0 then words[a/4]? else none }

private def checkAdd : IO Unit := do
  for (lo,hi) in [(0,0),(1,9),(9,1),(255,255)] do
    let some t := Darwin.InlineAdd.toSum (fragment 0xaa0903f5 0x8b150280 lo hi)
      | throw (IO.userError "missed byte path")
    unless t.regs 0 == lo + hi && t.pc == 92 do throw (IO.userError "wrong sum")
  -- Copy X20 instead of X9, or add X20 to itself. Both still yield 510.
  for bad in [fragment 0xaa1403f5 0x8b150280 255 255,
              fragment 0xaa0903f5 0x8b140280 255 255] do
    let some t := run 17 bad | throw (IO.userError "control did not execute")
    unless t.regs 0 == 510 && t.pc == 92 do throw (IO.userError "wrong control sum")
    if (Darwin.InlineAdd.toSum bad).isSome then throw (IO.userError "wrong byte path")
  IO.println "PASS byte sum"

-- LDRB W9, [X10] then LDRB W11, [X10, #1].
def sample (first second : BitVec 32) (v : BitVec 8) : State :=
  { pc := 0, sp := 0, regs := fun i => if i.val == 10 then 64 else 0,
    code := fun pc => if pc == 0 then some first else if pc == 4 then some second else none,
    mem := fun i => if i == 64 then some 255 else if i == 65 then some v else none }

def both (s : State) : Option State := do
  let a ← one 64 64 s
  one 64 65 a

open Darwin.Stream

-- Synthetic caller, starting at read(3, buf, 8). X19..X22 survive replies.
-- For small sums the code emits one digit into buf+4 beside a preset newline.
def caller (digit : BitVec 32) : State :=
  let words : Array (BitVec 32) := #[
    0xd2800060, 0x91000a61, 0xd28000c2, 0xd63f0280, -- read(3, buf+2, 6)
    0xd2800060, 0xd63f02a0,                         -- close(3)
    0x39400269, 0x3940066b,                         -- ldrb w9,[x19] and w11,[x19,#1]
    0x8b0b0129, digit, 0x39001269,                  -- add, convert, strb
    0xd2800020, 0x91001261, 0xd2800042, 0xd63f02c0] -- write(1, buf+4, 2)
  { pc := readTarget, sp := 4096,
    regs := fun i => match i.val with
      | 0 => 3
      | 1 | 19 => 4096
      | 2 => 8
      | 20 => readTarget
      | 21 => closeTarget
      | 22 => writeTarget
      | _ => 0
    code := fun a => if a % 4 == 0 then words[a / 4]? else none
    mem := fun a =>
      if 4096 ≤ a && a < 4104 then some (if a == 4101 then 10 else 0)
      else if cell.toNat ≤ a && a < cell.toNat + 4 then some 0 else none }

def checkCaller : IO Unit := do
  let some t := sumRequest (caller 0x9100c129) 0x0201 -- add x9,x9,#48
    | throw (IO.userError "missed read-to-write path")
  unless t.pc == writeTarget && t.regs 1 == 4100 && t.mem 4100 == some 51 do
    throw (IO.userError "expected a request for 3")
  let bad := caller 0x9100c529 -- add x9,x9,#49
  let some u := toOutput bad 0x0201 | throw (IO.userError "control missed write")
  unless u.mem 4100 == some 52 do throw (IO.userError "control did not produce 4")
  if (sumRequest bad 0x0201).isSome then throw (IO.userError "accepted wrong sum")

open Darwin.Call Darwin.ReadSearch

-- Reuse the read and close setup, then supply two loads into X9 and
-- enter the addition fragment with both bytes live.
private def joined (offset overwrite : BitVec 32) : State :=
  let s := caller 0
  let gap : Array (BitVec 32) := #[
    0xaa1303ea,0x39400149,0xaa0903f4,overwrite,
    offset,0x8b0b014a,0x39400149]
  let tail := fragment 0xaa0903f5 0x8b150280 0 0
  { s with code := fun a =>
      if a < 24 then s.code a
      else if a < 52 then if a % 4 == 0 then gap[(a-24)/4]? else none
      else tail.code (a-52) }

private def checkJoined : IO Unit := do
  let s := joined 0xd280002b 0xd2801fef
  for (w,n) in [(0,0),(0x0109,10),(0xff00,255),(0xffff,510)] do
    let some t := Darwin.InlineAdd.readAdd s w | throw (IO.userError "missed joined path")
    unless t.regs 0 == n && t.pc == 144 do throw (IO.userError "wrong joined result")
  for (bad,expected) in [(joined 0xd280000b 0xd2801fef,false),
                         (joined 0xd280002b 0xd2801ff4,true)] do
    let r := pair bad 65535
    let some e := untilChecked 4096 (atEOF 4096) 1024 r | throw (IO.userError "EOF")
    let some c := untilChecked 4096 atClose 1024 (reply e 0) | throw (IO.userError "close")
    let some u := run 7 (reply c 0) | throw (IO.userError "gap")
    let some t := Darwin.InlineAdd.toSum u | throw (IO.userError "missing ADD")
    unless t.regs 0 == 510 && (consume 4096 r).isSome == expected &&
        (Darwin.InlineAdd.readAdd bad 65535).isNone do throw (IO.userError "invalid control")
  IO.println "PASS joined loads and sum"

open Darwin.ReadWrite

-- Append the four words at file offset 54812 in the same optimized image.
-- Synthetic frame: FP = 12272, result at 8192, saved pointer at 12160.
private def withStore (store : BitVec 32) : State :=
  let s := joined 0xd280002b 0xd2801fef
  let ops := #[0xd3403c00,0xaa0003f1,0xf85903aa,store]
  { s with
    regs := fun i => if i.val == 29 then 12272 else s.regs i
    code := fun a => if a < 144 then s.code a else
      if a % 4 == 0 then ops[(a-144)/4]? else none
    mem := fun a => if 12160 ≤ a && a < 12168 then some (if a == 12161 then 32 else 0)
      else s.mem a }

private def checkStore : IO Unit := do
  let s := withStore 0x79000140
  for (w,lo,hi) in [(0,0,0),(0xff00,255,0),(0x01ff,0,1),(0xffff,254,1)] do
    let some u := readSpill s w | throw (IO.userError "missed result store")
    unless u.mem 8192 == some lo && u.mem 8193 == some hi && u.pc == 160 do
      throw (IO.userError "wrong stored sum")
  for i in List.range 8 do
    let bad := { s with mem := fun a => if a == 12160+i then none else s.mem a }
    let some t := Darwin.InlineAdd.readAdd bad 65535 | throw (IO.userError "missed ADD")
    let some u := run 4 t | throw (IO.userError "missed raw store")
    unless (readSpill bad 65535).isNone && ((u.mem 8192 == some 254) == (i != 1)) do
      throw (IO.userError "missing pointer byte")
  let moved := { s with mem := fun a => if a == 12160 then some 2 else s.mem a }
  for bad in [moved, withStore 0x79000540] do
    let some t := Darwin.InlineAdd.readAdd bad 65535 | throw (IO.userError "missed ADD")
    let some u := run 4 t | throw (IO.userError "missed displaced store")
    unless u.mem 8194 == some 254 && u.mem 8195 == some 1 && (readSpill bad 65535).isNone do
      throw (IO.userError "accepted displaced store")
  -- The raw store still writes 510 when its address falls below SP.
  let some t := Darwin.InlineAdd.readAdd s 65535 | throw (IO.userError "boundary ADD")
  for (sp,accept) in [(8192,true),(8208,false)] do
    let edge := { t with sp := sp }
    let some u := run 4 edge | throw (IO.userError "boundary store")
    unless u.mem 8192 == some 254 && u.mem 8193 == some 1 &&
        (spill edge).isSome == accept do throw (IO.userError "stack boundary")
  IO.println "PASS framed result store"

def main : IO Unit := do
  checkCaller
  let s := sample 0x39400149 0x3940054b 7
  let some t := both s | throw (IO.userError "missed valid loads")
  unless t.pc == 8 && t.regs 9 == 255 && t.regs 11 == 7 do
    throw (IO.userError "wrong registers")
  -- Equal bytes make a duplicate read invisible in the result registers.
  let duplicate := sample 0x39400149 0x3940014b 255
  let some u := run 2 duplicate | throw (IO.userError "duplicate did not execute")
  unless u.regs 9 == 255 && u.regs 11 == 255 do throw (IO.userError "wrong control")
  let absent := { s with mem := fun i => if i == 64 then some 255 else none }
  for (label, bad) in [
    ("duplicate address", duplicate),
    ("missing second byte", absent),
    ("discarded destination", sample 0x3940015f 0x3940054b 7),
    ("halfword load", sample 0x79400149 0x3940054b 7),
    ("byte store", sample 0x39400149 0x3900054b 7)] do
    if (both bad).isSome then throw (IO.userError s!"accepted invalid loads: {label}")
  IO.println "PASS byte loads"
  checkAdd
  checkJoined
  checkStore
