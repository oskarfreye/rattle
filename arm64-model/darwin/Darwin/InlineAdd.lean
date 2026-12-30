-- SPDX-License-Identifier: Apache-2.0
import A64.ByteTrack
import Darwin.InlineRead

namespace Darwin.InlineAdd
open A64 Darwin.Stream

/-- Starting just after the second byte load, track X20 and X9 through
    the two masks via X0. Each pair names the registers after one step. -/
def path : List (ByteTrack.R × ByteTrack.R) :=
  List.replicate 5 (20,21) ++ [(0,21),(20,21),(20,0)] ++ List.replicate 8 (20,21)

def toSum (s : State) : Option State := do
  let p ← ByteTrack.follow 20 21 path 20 9 s
  guard ((p.code p.pc.toNat >>= decode) == some (.addReg 0 20 21 0))
  step p

/-- The input register values are hypotheses. No claim about where
    the bytes came from or how the sum is formatted. -/
theorem toSum_sound {s t : State} {w : Word} (ok : toSum s = some t)
    (lo : s.regs 20 = (w.extractLsb' 0 8).zeroExtend 64)
    (hi : s.regs 9 = (w.extractLsb' 8 8).zeroExtend 64) :
    ∃ p, run 16 s = some p ∧ (p.code p.pc.toNat >>= decode) = some (.addReg 0 20 21 0) ∧
      step p = some t ∧ (t.regs 0).toNat = sumOf w ∧ t.mem = p.mem := by
  simp [toSum,guard,Option.bind_eq_some_iff] at ok
  obtain ⟨p,tracked,⟨word,code,op⟩,st⟩ := ok
  obtain ⟨steps,x,y⟩ := ByteTrack.follow_sound tracked lo hi
  have add := step_of_decode code op (by rfl)
  have eq := Option.some.inj (st.symm.trans add)
  subst t
  refine ⟨p,steps,by simp [code,op],add,?_,rfl⟩
  change (p.regs 20 + (p.regs 21 <<< 0)).toNat = _
  rw [x,y]
  unfold sumOf
  simp [BitVec.toNat_add,BitVec.toNat_setWidth]
  omega

end Darwin.InlineAdd
