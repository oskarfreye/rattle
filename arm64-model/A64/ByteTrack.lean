-- SPDX-License-Identifier: Apache-2.0
import A64.Run
import Std.Tactic.BVDecide

/-! Track two zero-extended bytes across a sequence of register copies and
    masks. The schedule names the destination after each step. Only the
    transfers and non-clobbering instructions needed here are recognized. -/

namespace A64.ByteTrack
abbrev R := Fin 32

def untouched (r : R) : Instr → Bool
  | .orrReg d .. | .ubfm d .. | .ornReg d .. | .movZ d .. | .movK d ..
  | .subsReg d .. | .addReg d .. => r != d
  | .bCond .. => true
  | _ => false

private theorem other (s : State) (r d : R) (v : Word) (h : r ≠ d) :
    (writeReg s d v).regs r = s.regs r := by
  unfold writeReg
  split <;> simp [h]

private theorem frame (s : State) (i : Instr) {r : R} (h : untouched r i = true) :
    (exec s i).regs r = s.regs r := by
  cases i <;> simp only [untouched,bne_iff_ne,Bool.false_eq_true] at h <;> try contradiction
  all_goals simp only [exec]
  all_goals try rw [other _ _ _ _ h]; rfl
  all_goals first | rfl | (split <;> rfl)

def transfer (r d : R) (i : Instr) : Bool :=
  if r == d then untouched r i
  else r != 31 && d != 31 &&
    (i == .orrReg d 31 r 0 || i == .ubfm d r 0 7)

private theorem mask (v : BitVec 8) :
    bitfield false (v.zeroExtend 64) 0 7 = v.zeroExtend 64 := by
  simp [bitfield]
  bv_decide

private theorem transfer_sound {s : State} {r d : R} {i : Instr} {v : BitVec 8}
    (good : transfer r d i = true) (value : s.regs r = v.zeroExtend 64) :
    (exec s i).regs d = v.zeroExtend 64 := by
  unfold transfer at good
  split at good
  · rename_i eq
    rw [← beq_iff_eq.mp eq, frame s i good, value]
  simp only [Bool.and_eq_true,Bool.or_eq_true,beq_iff_eq,bne_iff_ne] at good
  obtain ⟨⟨rs,ds⟩,op⟩ := good
  have nr : r.val ≠ 31 := fun h => rs (Fin.ext h)
  have nd : d.val ≠ 31 := fun h => ds (Fin.ext h)
  have z : (31 : Fin 32).val = 31 := rfl
  rcases op with rfl|rfl
  · simp [exec,writeReg,readReg,nr,nd,value,z]
  · simp [exec,writeReg,readReg,nr,nd,value]
    exact mask v

/-- Follow both paths through the same fetched instructions. X31 cannot
    be a source or destination in a nonempty path. -/
def follow (x y : R) : List (R × R) → R → R → State → Option State
  | [], a, b, s => if a == x && b == y then some s else none
  | (d,e) :: rest, a, b, s => do
    let word ← s.code s.pc.toNat
    let i ← decode word
    guard (a != 31 && b != 31 && transfer a d i && transfer b e i)
    let t ← step s
    follow x y rest d e t

theorem follow_sound {x y a b : R} {s t : State} {u v : BitVec 8} {path : List (R × R)}
    (ok : follow x y path a b s = some t)
    (lo : s.regs a = u.zeroExtend 64) (hi : s.regs b = v.zeroExtend 64) :
    run path.length s = some t ∧ t.regs x = u.zeroExtend 64 ∧ t.regs y = v.zeroExtend 64 := by
  induction path generalizing s a b with
  | nil =>
    simp [follow] at ok
    obtain ⟨⟨rfl,rfl⟩,rfl⟩ := ok
    exact ⟨rfl,lo,hi⟩
  | cons p rest ih =>
    obtain ⟨d,e⟩ := p
    simp [follow,guard,Option.bind_eq_some_iff] at ok
    obtain ⟨word,mem,i,dec,⟨_,_,l,r⟩,q,st,next⟩ := ok
    have eq : exec s i = q := by
      simp [step,mem,dec] at st
      exact st.2
    subst q
    obtain ⟨steps,left,right⟩ := ih next (transfer_sound l lo) (transfer_sound r hi)
    exact ⟨by simpa [run,st] using steps,left,right⟩

end A64.ByteTrack
