-- Untrusted harness (ours): runs one instruction word through DeepMind's Arm64 model.
-- It imports their library (Apache 2.0, Copyright 2026 Google LLC) and changes none of it.
--
-- Input, one case per line, numbers in hex:
--     WORD PC DATA SP NZCV X0 ... X30 [V0 ... V31]   (the vector registers are optional)
-- `WORD` sits at `PC` (read-execute). The 256 bytes at `DATA` hold `(i*37+11) mod 256` at offset
-- `i` (read-write). Every other address is unmapped. Output, one line per case:
--     WORD STATUS PC NZCV SP X0 ... X30 BYTES V0 ... V31 | THEIR DECODING
-- STATUS is `ok`, `undecoded` (their decoder returns none: the model halts) or `stop`
-- (the step ended in a status other than Running, a fault).
import Arm64
open Arm64 AsmCore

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

def gpr (i : Nat) : BitVec 5 := BitVec.ofNat 5 i

def nzcvOf (ps : PState) : Nat :=
  (if ps.n then 8 else 0) + (if ps.z then 4 else 0) + (if ps.c then 2 else 0) + (if ps.v then 1 else 0)

def mkMem (pc data : Nat) (word : Nat) : Mem LinuxVmMeta :=
  ⟨fun a =>
    let n := a.toNat
    if pc ≤ n ∧ n < pc + 4 then
      some (some (Perm.rx, VmMeta.defaultMeta), (BitVec.ofNat 32 word).extractLsb' (8 * (n - pc)) 8)
    else if data ≤ n ∧ n < data + 256 then
      some (some (Perm.rw, VmMeta.defaultMeta), BitVec.ofNat 8 (initByte (n - data)))
    else none⟩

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
    let s0 : State := {
      pc := BitVec.ofNat 64 pc, sp := BitVec.ofNat 64 sp,
      pstate := PState.ofBits4 (BitVec.ofNat 4 nz), status := .Running, os := {} }
    let s1 := (List.range 31).foldl (fun st i => st.writeReg64 (.gpr (gpr i)) (BitVec.ofNat 64 x[i]!)) s0
    let s2 := (List.range 32).foldl (fun st i => st.writeVReg128 (gpr i) (BitVec.ofNat 128 (vs.getD i 0))) s1
    let s := s2.setMem (mkMem pc data word)
    let report (tag : String) (t : State) (view : String) : String :=
      let xs := (List.range 31).map fun i => showHex (t.readReg64 (.gpr (gpr i))).toNat
      let bytes := String.join ((List.range 256).map fun i =>
        pad2 (t.mem.read8 (BitVec.ofNat 64 (data + i))).toNat)
      s!"{showHex word} {tag} {showHex t.pc.toNat} {showHex (nzcvOf t.pstate)} {showHex t.sp.toNat} " ++
        s!"{" ".intercalate xs} {bytes} " ++
        s!"{" ".intercalate ((List.range 32).map fun i => showHex (t.readVReg128 (gpr i)).toNat)} | {view}"
    match decode (BitVec.ofNat 32 word) with
    | none => report "undecoded" s "none"
    | some inst =>
      let t := execInstPure inst s
      let view := "decoded"
      report (if t.status == .Running then "ok" else "stop") t view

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
