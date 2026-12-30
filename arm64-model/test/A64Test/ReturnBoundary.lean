-- SPDX-License-Identifier: Apache-2.0
import A64.Boundary
import A64Test.Calls

namespace A64Test.Functions
open A64 A64.Boundary

/-- A linked function can be checked by the same instruction search as a
host call when the caller's return site is outside the installed image. -/
theorem external_return (ops : List Op) (s : State)
    (image : loaded s.code s.pc (emit ops)) (space : stackBytes ops ≤ s.sp.toNat)
    (aligned : s.sp.toNat % 16 = 0) (external : s.code (s.regs 30).toNat = none) :
    ∃ t, Returns s t (eval ops (s.regs 0) (s.regs 1)) (stackBytes ops) ∧
      ∀ fuel, seekBoundary (fun q => q.pc == s.regs 30) fuel s =
        if (emit ops).length < fuel then some t else none := by
  obtain ⟨t,path,ret⟩ := correct ops s image space aligned
  exact ⟨t,ret,seek_exact path (by rw [ret.code,ret.pc,external]) (by simp [ret.pc])⟩

theorem wrong_return (ops : List Op) (s : State)
    (image : loaded s.code s.pc (emit ops)) (space : stackBytes ops ≤ s.sp.toNat)
    (aligned : s.sp.toNat % 16 = 0) (external : s.code (s.regs 30).toNat = none)
    {pc : Word} (wrong : s.regs 30 ≠ pc) (fuel : Nat) :
    seekBoundary (fun q => q.pc == pc) fuel s = none := by
  obtain ⟨t,path,ret⟩ := correct ops s image space aligned
  exact reject path (by rw [ret.code,ret.pc,external]) (by simp [ret.pc,wrong]) fuel

#print axioms external_return
#print axioms wrong_return
end A64Test.Functions
