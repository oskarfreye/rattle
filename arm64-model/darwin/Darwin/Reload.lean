-- SPDX-License-Identifier: Apache-2.0
import Darwin.ReadWrite
open A64 Darwin.Call Darwin.Stream Darwin.ReadWrite
namespace Darwin.Reload

/- The optimized file-sum reads the stored result with LDRH W9, [X20].
   Count model steps from the state after the store. Other loads, including
   the same opcode at another address, are not the end of this interval. -/

def samePair (a : Word) (u v : State) : Bool :=
  (List.range 2).all (fun j => v.mem (a.toNat+j) == u.mem (a.toNat+j))

def isReload (a : Word) (v : State) : Bool :=
  v.regs 20 == a && (v.code v.pc.toNat >>= decode) == some (.ldrPart 1 9 20 0)

def seekReload (a : Word) (u : State) : Nat → State → Option State
  | 0,_ => none
  | n+1,v => do
    guard (samePair a u v)
    if isReload a v then some v else step v >>= seekReload a u n

def Stable (a : Word) (u v : State) (k : Nat) : Prop :=
  ∀ i ≤ k, ∀ x, run i v = some x → samePair a u x = true

/-- The search stops before executing the matching load. It consumes
    one unit to inspect that state, so its threshold is k + 1. -/
theorem exact_budget {a : Word} {u v t : State} {fuel : Nat}
    (hit : seekReload a u fuel v = some t) :
    ∃ k < fuel, run k v = some t ∧ Stable a u v k ∧ isReload a t = true ∧
      (∀ i < k, ∀ x, run i v = some x → isReload a x = false) ∧
      ∀ n, seekReload a u n v = if k < n then some t else none := by
  induction fuel generalizing v with
  | zero => simp [seekReload] at hit
  | succ n ih =>
    by_cases good : samePair a u v = true
    · by_cases here : isReload a v = true
      · simp [seekReload,good,guard,here] at hit
        subst t
        refine ⟨0,by omega,rfl,?_,here,?_,?_⟩
        · intro i hi x h
          have : i = 0 := by omega
          subst i
          simp [run] at h
          exact h ▸ good
        · intro i hi
          omega
        · intro m
          cases m <;> simp [seekReload,good,guard,here]
      · simp [seekReload,good,guard,here,Option.bind_eq_some_iff] at hit
        obtain ⟨w,st,more⟩ := hit
        obtain ⟨k,lt,steps,safe,last,first,cost⟩ := ih more
        refine ⟨k+1,by omega,by simp [run,st,steps],?_,last,?_,?_⟩
        · intro i hi x h
          cases i with
          | zero =>
            simp [run] at h
            exact h ▸ good
          | succ j => exact safe j (by omega) x (by simpa [run,st] using h)
        · intro i hi x h
          cases i with
          | zero =>
            simp [run] at h
            subst x
            simpa using here
          | succ j => exact first j (by omega) x (by simpa [run,st] using h)
        · intro m
          cases m <;> simp [seekReload,good,guard,here,st,cost]
    · simp [seekReload,good,guard,Option.bind_eq_some_iff] at hit

def followReload (fuel : Nat) (u : State) (addr : Word) : Option State := do
  guard (decide (addr.toNat + 2 ≤ 2^64) && present u addr.toNat 2)
  let v ← seekReload addr u fuel u
  takes (.ldrPart 1 9 20 0) v

/-- For any successful budget the threshold is the exact number of A64
    steps through the load. This is not a time or cycle bound. The two
    bytes must have their initial values at each instruction boundary.
    A store of the same value is allowed. -/
theorem reload_sound {u z : State} {a : Word} {fuel : Nat}
    (ok : followReload fuel u a = some z) :
    a.toNat + 2 ≤ 2^64 ∧ present u a.toNat 2 = true ∧
    (∃ k < fuel, Stable a u u k ∧ run (k+1) u = some z ∧
      (∃ v, run k u = some v ∧ isReload a v = true) ∧
      (∀ i < k, ∀ x, run i u = some x → isReload a x = false) ∧
      ∀ n, followReload n u a = if k < n then some z else none) ∧
    z.regs 9 = load u 1 a := by
  have bounds : (decide (a.toNat + 2 ≤ 2^64) && present u a.toNat 2) = true := by
    cases h : (decide (a.toNat + 2 ≤ 2^64) && present u a.toNat 2) with
    | true => rfl
    | false =>
      rw [followReload,h] at ok
      change (none : Option State) = some z at ok
      contradiction
  rw [followReload,bounds] at ok
  simp [guard] at ok
  obtain ⟨v,hit,last⟩ := Option.bind_eq_some_iff.mp ok
  obtain ⟨k,lt,runOK,safe,op,first,cost⟩ := exact_budget hit
  have fit := of_decide_eq_true (Bool.and_eq_true _ _ |>.mp bounds).1
  refine ⟨fit,(Bool.and_eq_true _ _ |>.mp bounds).2,?_,?_⟩
  · refine ⟨k,lt,safe,run_join runOK (show run 1 v = some z by simp [run,(took last).1]),
      ⟨v,runOK,op⟩,first,?_⟩
    intro n
    rw [followReload,bounds]
    by_cases enough : k < n <;> simp [guard,cost,enough,last]
  have mem := safe k (by omega) v runOK
  simp [samePair,List.all_eq_true] at mem
  simp [isReload] at op
  have addr := op.1
  have inst := (took last).2
  rw [←inst]
  change load v 1 (v.regs 20 + 0) = _
  rw [addr,show a + 0 = a by simp]
  have same (j : Nat) (hj : j < 2) :
      readByte v (a + BitVec.ofNat 64 j) = readByte u (a + BitVec.ofNat 64 j) := by
    have eq : (a + BitVec.ofNat 64 j).toNat = a.toNat + j := by
      rw [BitVec.toNat_add,BitVec.toNat_ofNat,Nat.mod_eq_of_lt (by omega : j < 2^64)]
      exact Nat.mod_eq_of_lt (by omega)
    unfold readByte
    rw [eq,mem j hj]
  unfold load
  change BitVec.ofNat 64 (256 * (256 * 0 + (readByte v (a + BitVec.ofNat 64 1)).toNat) +
      (readByte v (a + BitVec.ofNat 64 0)).toNat) = _
  rw [same 1 (by decide),same 0 (by decide)]
  rfl

end Darwin.Reload
