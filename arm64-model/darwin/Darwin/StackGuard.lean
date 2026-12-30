-- SPDX-License-Identifier: Apache-2.0
import A64.Run

open A64
namespace Darwin.StackGuard

/-- B.GE uses signed order. The stack addresses here are in the low half. -/
theorem signed_ge (x y : Word) (hx : x.toNat < 2^63) (hy : y.toNat < 2^63) :
    condHolds (addFlags x (~~~y) 1) 10 = true ↔ y.toNat ≤ x.toNat := by
  have test (f : Flags) : condHolds f 10 = (f.n == f.v) := rfl
  rw [test]
  have nx : x.msb = false := by rw [BitVec.msb_eq_decide]; simp; omega
  have ny : y.msb = false := by rw [BitVec.msb_eq_decide]; simp; omega
  simp only [addFlags, nx, ny, BitVec.msb_not]
  rw [BitVec.msb_eq_decide,BitVec.toNat_add,BitVec.toNat_add,BitVec.toNat_not]
  simp
  omega

def words : List (BitVec 32) := [0xeb1c013f,0x5400004a]

private theorem negative (x y : Word) (hx : 2^63 ≤ x.toNat) (hy : y.toNat < 2^63) :
    condHolds (addFlags x (~~~y) 1) 10 = false := by
  have test (f : Flags) : condHolds f 10 = (f.n == f.v) := rfl
  have nx : x.msb = true := by rw [BitVec.msb_eq_decide]; simp; omega
  have ny : y.msb = false := by rw [BitVec.msb_eq_decide]; simp; omega
  rw [test]
  simp only [addFlags,nx,ny,BitVec.msb_not]
  cases (x + ~~~y + BitVec.ofNat 64 1).msb <;> rfl

private theorem branch_at {s : State} (code : loaded s.code s.pc words)
    (limit : (s.regs 28).toNat < 2^63) :
    ∃ t, run 2 s = some t ∧
      t.pc = (if (s.regs 9).toNat < 2^63 ∧ (s.regs 28).toNat ≤ (s.regs 9).toNat then s.pc + 12 else s.pc + 8) ∧
      t.regs = s.regs ∧ t.sp = s.sp ∧ t.mem = s.mem ∧ t.code = s.code := by
  obtain ⟨a,b,_⟩ := code
  have da : decode 0xeb1c013f#32 = some (.subsReg 31 9 28 0) := by decide
  have db : decode 0x5400004a#32 = some (.bCond 10 2) := by decide
  rw [run_of_decode 1 a da rfl,
      run_of_decode (s := exec s (.subsReg 31 9 28 0)) 0 b db rfl]
  let r := exec s (.subsReg 31 9 28 0)
  have taken : condHolds r.flags 10 = true ↔ (s.regs 9).toNat < 2^63 ∧ (s.regs 28).toNat ≤ (s.regs 9).toNat := by
    change condHolds (addFlags (s.regs 9) (~~~(s.regs 28 <<< 0)) 1) 10 = true ↔ _
    rw [BitVec.shiftLeft_zero]
    by_cases low : (s.regs 9).toNat < 2^63
    · rw [and_iff_right low]
      exact signed_ge _ _ low limit
    · rw [negative _ _ (by omega) limit]
      simp [low]
  change ∃ t, some (exec r (.bCond 10 2)) = some t ∧ _
  rw [exec]
  by_cases fit : (s.regs 9).toNat < 2^63 ∧ (s.regs 28).toNat ≤ (s.regs 9).toNat
  · rw [if_pos (taken.mpr fit),if_pos fit]
    refine ⟨_,rfl,?_,rfl,rfl,rfl,rfl⟩
    change s.pc + 4 + 8 = s.pc + 12
    rw [BitVec.add_assoc]
    rfl
  · rw [if_neg (mt taken.mp fit),if_neg fit]
    refine ⟨_,rfl,?_,rfl,rfl,rfl,rfl⟩
    change s.pc + 4 + 4 = s.pc + 8
    rw [BitVec.add_assoc]
    rfl

/-- The two words after the frame subtraction skip the overflow branch
    exactly when the candidate SP in X9 reaches the stack limit in X28.
    The next instruction on either path is outside this theorem. -/
theorem branch {s : State} (code : loaded s.code s.pc words)
    (candidate : (s.regs 9).toNat < 2^63) (limit : (s.regs 28).toNat < 2^63) :
    ∃ t, run 2 s = some t ∧
      t.pc = (if (s.regs 28).toNat ≤ (s.regs 9).toNat then s.pc + 12 else s.pc + 8) ∧
      t.regs = s.regs ∧ t.sp = s.sp ∧ t.mem = s.mem ∧ t.code = s.code := by
  simpa only [and_iff_right candidate] using branch_at code limit

/-- Express the same decision in terms of the frame size. The caller must
    establish the subtraction without wraparound and the two fetched words.
    This does not check the spill area, the stack mapping or either successor. -/
theorem frame_branch {s : State} {size : Nat} (code : loaded s.code s.pc words)
    (sub : (s.regs 9).toNat + size = s.sp.toNat)
    (stack : s.sp.toNat < 2^63) (limit : (s.regs 28).toNat < 2^63) :
    ∃ t, run 2 s = some t ∧
      t.pc = (if (s.regs 28).toNat + size ≤ s.sp.toNat then s.pc + 12 else s.pc + 8) ∧
      t.regs = s.regs ∧ t.sp = s.sp ∧ t.mem = s.mem ∧ t.code = s.code := by
  have cmp : (s.regs 28).toNat + size ≤ s.sp.toNat ↔
      (s.regs 28).toNat ≤ (s.regs 9).toNat := by omega
  simp only [cmp]
  exact branch code (by omega) limit

/-- The subtraction may wrap. When the frame exceeds SP, X9 is negative
    in signed order and B.GE falls through even if the compare overflows.
    As above, the two fetched instructions do not execute the successor. -/
theorem frame_branch_mod {s : State} {size : Nat} (code : loaded s.code s.pc words)
    (sub : s.regs 9 = s.sp - BitVec.ofNat 64 size) (frame : size ≤ 2^63)
    (stack : s.sp.toNat < 2^63) (limit : (s.regs 28).toNat < 2^63) :
    ∃ t, run 2 s = some t ∧
      t.pc = (if (s.regs 28).toNat + size ≤ s.sp.toNat then s.pc + 12 else s.pc + 8) ∧
      t.regs = s.regs ∧ t.sp = s.sp ∧ t.mem = s.mem ∧ t.code = s.code := by
  have cmp : (s.regs 28).toNat + size ≤ s.sp.toNat ↔
      (s.regs 9).toNat < 2^63 ∧ (s.regs 28).toNat ≤ (s.regs 9).toNat := by
    rw [sub, BitVec.toNat_sub, BitVec.toNat_ofNat]
    omega
  simp only [cmp]
  exact branch_at code limit

end Darwin.StackGuard
