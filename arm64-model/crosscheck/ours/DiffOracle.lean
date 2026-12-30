-- Copyright 2026 Open Rattle contributors
-- SPDX-License-Identifier: Apache-2.0
import A64

/-! Our model's half of the cross-check with DeepMind's model (`crosscheck/`).

Same input and output lines as `dmoracle/DmOracle.lean`:

    in:  WORD PC DATA SP NZCV X0 ... X30           (hex)
    out: WORD STATUS PC NZCV SP X0 ... X30 BYTES | VIEW

`WORD` sits at `PC` and nothing else is code. The 256 bytes at `DATA` hold `(i*37+11) mod 256`
at offset `i`; no other address is mapped. STATUS is `ok`, `undecoded` (our `decode` is `none`)
or `stop` (our `step` is `none`, for example when the word is not at `PC`). -/

open A64

deriving instance Repr for Instr

def hexDigit (c : Char) : Option Nat :=
  if '0' ≤ c ∧ c ≤ '9' then some (c.toNat - '0'.toNat)
  else if 'a' ≤ c ∧ c ≤ 'f' then some (c.toNat - 'a'.toNat + 10)
  else if 'A' ≤ c ∧ c ≤ 'F' then some (c.toNat - 'A'.toNat + 10)
  else none

def parseHex (s : String) : Option Nat :=
  s.toList.foldl (fun acc c => do
    let a ← acc
    let d ← hexDigit c
    pure (a * 16 + d)) (some 0)

def showHex (n : Nat) : String := String.ofList (Nat.toDigits 16 n)
def pad2 (n : Nat) : String := let s := showHex n; if s.length < 2 then "0" ++ s else s
def initByte (i : Nat) : Nat := (i * 37 + 11) % 256

def reg (i : Nat) : Fin 32 := ⟨i % 32, Nat.mod_lt _ (by decide)⟩

def nzcvOf (f : Flags) : Nat :=
  (if f.n then 8 else 0) + (if f.z then 4 else 0) + (if f.c then 2 else 0) + (if f.v then 1 else 0)

def runLine (line : String) : String :=
  let fields := (line.splitOn " ").filter (· ≠ "")
  match fields.mapM parseHex with
  | none => s!"bad line: {line}"
  | some nums =>
    if nums.length != 36 && nums.length != 68 then s!"bad line: {line}" else
    let word := nums[0]!
    let pc := nums[1]!
    let data := nums[2]!
    let sp := nums[3]!
    let nz := nums[4]!
    let x := (nums.drop 5).toArray
    let vs := (nums.drop 36).toArray
    let s : State :=
      { regs := fun i => if i.val < 31 then BitVec.ofNat 64 x[i.val]! else 0
        sp := BitVec.ofNat 64 sp
        pc := BitVec.ofNat 64 pc
        code := fun a => if a == pc then some (BitVec.ofNat 32 word) else none
        mem := fun a =>
          if data ≤ a ∧ a < data + 256 then some (BitVec.ofNat 8 (initByte (a - data))) else none
        flags := { n := nz &&& 8 != 0, z := nz &&& 4 != 0, c := nz &&& 2 != 0, v := nz &&& 1 != 0 }
        vregs := fun i => BitVec.ofNat 128 (vs.getD i.val 0) }
    let report (tag : String) (t : State) (view : String) : String :=
      let xs := (List.range 31).map fun i => showHex (t.regs (reg i)).toNat
      let bytes := String.join ((List.range 256).map fun i =>
        pad2 (readByte t (BitVec.ofNat 64 (data + i))).toNat)
      s!"{showHex word} {tag} {showHex t.pc.toNat} {showHex (nzcvOf t.flags)} {showHex t.sp.toNat} " ++
        s!"{" ".intercalate xs} {bytes} " ++
        s!"{" ".intercalate ((List.range 32).map fun i => showHex (t.vregs (reg i)).toNat)} | {view}"
    match decode (BitVec.ofNat 32 word) with
    | none => report "undecoded" s "none"
    | some i =>
      match step s with
      | none => report "stop" s (reprStr i)
      | some t => report "ok" t (reprStr i)

partial def loop (h : IO.FS.Stream) (out : IO.FS.Stream) : IO Unit := do
  let line ← h.getLine
  if line.isEmpty then return
  let line := line.trimAscii.toString
  if line.isEmpty then loop h out else
  out.putStrLn (runLine line)
  loop h out

def main : IO UInt32 := do
  loop (← IO.getStdin) (← IO.getStdout)
  return 0
