-- SPDX-License-Identifier: Apache-2.0
import A64.Run
namespace A64.Boundary

/-! Stop at the first missing instruction. The expected event must match
there. A missing word elsewhere or exhausted fuel rejects the trace. -/

def seekBoundary (ok : State → Bool) : Nat → State → Option State
  | 0, _ => none
  | n+1, s =>
    if (s.code s.pc.toNat).isNone then
      if ok s then some s else none
    else step s >>= seekBoundary ok n

theorem seek_sound (ok : State → Bool) (n : Nat) (s t : State)
    (h : seekBoundary ok n s = some t) :
    ∃ k < n, run k s = some t ∧ t.code t.pc.toNat = none ∧ ok t = true := by
  induction n generalizing s with
  | zero => simp [seekBoundary] at h
  | succ n ih =>
    rw [seekBoundary] at h
    split at h
    · rename_i missing
      split at h
      · rename_i good
        cases Option.some.inj h
        exact ⟨0,by omega,rfl,by simpa using missing,good⟩
      · contradiction
    · obtain ⟨u,st,tail⟩ := Option.bind_eq_some_iff.mp h
      obtain ⟨k,lt,path,boundary,good⟩ := ih u tail
      exact ⟨k+1,by omega,by simp [run,st,path],boundary,good⟩

/-- The search inspects the starting state. Reaching the first missing word
    after k instructions takes exactly k+1 units of search fuel. -/
theorem seek_exact {ok : State → Bool} {s t : State} {k : Nat}
    (path : run k s = some t) (missing : t.code t.pc.toNat = none) (hit : ok t = true) :
    ∀ m, seekBoundary ok m s = if k < m then some t else none := by
  induction k generalizing s with
  | zero =>
    simp [run] at path
    subst s
    intro m
    cases m <;> simp [seekBoundary,missing,hit]
  | succ k ih =>
    rw [run] at path
    obtain ⟨u,st,tail⟩ := Option.bind_eq_some_iff.mp path
    have present : (s.code s.pc.toNat).isNone = false := by
      cases h : s.code s.pc.toNat with
      | none => simp [step,h] at st
      | some _ => rfl
    intro m
    cases m <;> simp [seekBoundary,present,st,ih tail]

theorem seek_complete {ok : State → Bool} {s t : State} {k n : Nat}
    (lt : k < n) (steps : run k s = some t) (missing : t.code t.pc.toNat = none)
    (good : ok t = true) : seekBoundary ok n s = some t := by
  rw [seek_exact steps missing good,if_pos lt]

/-- Acceptance can be characterized without any platform event type. -/
theorem accepts_iff {ok : State → Bool} {s t : State} {fuel : Nat} :
    seekBoundary ok fuel s = some t ↔
    ∃ k < fuel, run k s = some t ∧ t.code t.pc.toNat = none ∧ ok t = true := by
  refine ⟨seek_sound _ _ _ _, ?_⟩
  rintro ⟨k,lt,steps,missing,good⟩
  exact seek_complete lt steps missing good

/-- More fuel cannot skip a missing word that fails the predicate. -/
theorem reject {ok : State → Bool} {s t : State} {k : Nat}
    (path : run k s = some t) (missing : t.code t.pc.toNat = none) (bad : ok t = false)
    (fuel : Nat) : seekBoundary ok fuel s = none := by
  cases h : seekBoundary ok fuel s with
  | none => rfl
  | some u =>
    obtain ⟨j,_,steps,miss,good⟩ := accepts_iff.mp h
    have a := seek_exact (ok := fun _ => true) path missing rfl (k+j+1)
    have b := seek_exact (ok := fun _ => true) steps miss rfl (k+j+1)
    rw [if_pos (by omega)] at a b
    have eq := Option.some.inj (a.symm.trans b)
    rw [← eq,bad] at good
    contradiction

end A64.Boundary
