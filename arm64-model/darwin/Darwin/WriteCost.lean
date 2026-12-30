-- SPDX-License-Identifier: Apache-2.0
import Darwin.FixtureCalls
namespace Darwin.WriteCost

/-! Compare two linked file-sum images on the same read result and the same
positive write replies. Count A64 instructions after the second byte load to
the first write, then from each scripted reply to the next write or exit.
Host execution, errors and timing are outside this comparison. -/
open A64 Darwin.Stream Darwin.StartupSearch Darwin.PositiveWrites Darwin.WriteSearch
open Darwin.PairSum Darwin.Write

/-- Count only A64 steps between a scripted write reply and the next missing fetch. -/
def distance : Nat → Nat → State → Option (Nat × State)
  | 0, _, _ => none
  | fuel+1, acc, s =>
    if (s.code s.pc.toNat).isNone then some (acc,s)
    else step s >>= distance fuel (acc+1)

theorem measures {n : Nat} {s t : State}
    (hit : seekBoundary (fun _ => true) n s = some t) (a : Nat) :
    ∃ k < n, distance n a s = some (a+k,t) ∧ run k s = some t ∧
      ∀ m, seekBoundary (fun _ => true) m s = if k < m then some t else none := by
  induction n generalizing s a with
  | zero => simp [seekBoundary] at hit
  | succ n ih =>
    rw [seekBoundary] at hit
    cases h : s.code s.pc.toNat with
    | none =>
      simp [h] at hit
      subst t
      exact ⟨0,by omega,by simp [distance,h],rfl,seek_exact (k:=0) rfl h rfl⟩
    | some word =>
      simp [h,Option.bind_eq_some_iff] at hit
      obtain ⟨u,st,tail⟩ := hit
      obtain ⟨k,lt,dist,path,threshold⟩ := ih tail (a+1)
      refine ⟨k+1,by omega,?_,by simp [run,st,path],?_⟩
      · rw [distance]
        simp [h,st,dist,Nat.add_assoc,Nat.add_comm 1 k]
      · intro m
        cases m <;> simp [seekBoundary,h,st,threshold]

def measure : List Nat → State → Option (List Nat × State)
  | [],s => some ([],s)
  | n::ns,s => do
    let (k,u) ← distance 2048 0 (reply s (BitVec.ofNat 64 n))
    let (ks,t) ← measure ns u
    return (k::ks,t)

inductive Exact : List Nat → List Nat → State → State → Prop where
  | done (s) : Exact [] [] s s
  | next {s u t : State} {n k : Nat} {ns ks : List Nat}
      (lt : k < 2048)
      (steps : run k (reply s (BitVec.ofNat 64 n)) = some u)
      (threshold : ∀ m, seekBoundary (fun _ => true) m (reply s (BitVec.ofNat 64 n)) =
        if k < m then some u else none)
      (rest : Exact ns ks u t) : Exact (n::ns) (k::ks) s t

theorem measured {ns : List Nat} {bs : List (BitVec 8)} {s t : State}
    (ok : dynamicFinish ns bs s = some t) :
    ∃ ks, measure ns s = some (ks,t) ∧ Exact ns ks s t := by
  induction ns generalizing s bs with
  | nil =>
    simp [dynamicFinish] at ok
    obtain ⟨_,rfl⟩ := ok
    exact ⟨[],rfl,.done _⟩
  | cons n ns ih =>
    rw [dynamicFinish] at ok
    split at ok
    · obtain ⟨u,hit,tail⟩ := Option.bind_eq_some_iff.mp ok
      obtain ⟨k,lt,dist,path,threshold⟩ := measures hit 0
      obtain ⟨ks,recOk,steps⟩ := ih tail
      exact ⟨k::ks,by simp [measure,dist,recOk],.next lt path threshold steps⟩
    · contradiction

theorem tracked {b : ByteArray} {w : Word} {s t : State} {plan : List Nat}
    (start : Darwin.FixtureCalls.track b w = some s)
    (finish : Darwin.FixtureCalls.finishVia b plan s = some t) :
    Darwin.FixtureCalls.Followed b plan s t ∧
    DynamicCompleted plan (lineBytes (sumOf w)) s t ∧
    ∃ ks, measure plan s = some (ks,t) ∧ Exact plan ks s t := by
  obtain ⟨_,path,complete⟩ := Darwin.FixtureCalls.complete_via start finish
  refine ⟨path,complete,?_⟩
  rw [Darwin.FixtureCalls.finishVia] at finish
  obtain ⟨_,_,h⟩ := Option.bind_eq_some_iff.mp finish
  unfold observedDynamic at h
  split at h
  · exact measured h
  · contradiction


open Darwin.FixtureCalls

def evaluate (b : ByteArray) (s : State) (plan : List Nat) : Option Nat := do
  let _ ← finishVia b plan s
  let (ks,_) ← measure plan s
  return ks.sum

def Cost (b : ByteArray) (s : State) (w : Word) (plan : List Nat) (n : Nat) : Prop :=
  ∃ ks t, ks.sum = n ∧ Exact plan ks s t ∧ Followed b plan s t ∧
    DynamicCompleted plan (lineBytes (sumOf w)) s t

theorem cost_sound {b : ByteArray} {s : State} {w : Word} {plan : List Nat} {n : Nat}
    (start : track b w = some s) (hit : evaluate b s plan = some n) :
    Cost b s w plan n := by
  obtain ⟨t,finish,rest⟩ := Option.bind_eq_some_iff.mp hit
  obtain ⟨path,complete,ks,ok,exactSteps⟩ := tracked start finish
  simp [ok] at rest
  exact ⟨ks,t,rest,exactSteps,path,complete⟩

def Valid (w : Word) (plan : List Nat) : Prop :=
  plan.sum = (lineBytes (sumOf w)).length ∧ ∀ n ∈ plan, 0 < n

theorem same {s v w : State} {k j : Nat}
    (a : ∀ m, seekBoundary (fun _ => true) m s = if k < m then some v else none)
    (b : ∀ m, seekBoundary (fun _ => true) m s = if j < m then some w else none) :
    k = j ∧ v = w := by
  have one := a (k+1)
  rw [b] at one
  have two := a (j+1)
  rw [b] at two
  have eq : k = j := by
    apply Classical.byContradiction
    intro ne
    rcases Nat.lt_or_gt_of_ne ne with h|h
    · simp [show ¬j < k+1 by omega] at one
    · simp [show ¬k < j+1 by omega] at two
  subst j
  exact ⟨rfl,by simpa using two.symm⟩

theorem unique {plan ks js : List Nat} {s t u : State}
    (x : Exact plan ks s t) (y : Exact plan js s u) : ks = js := by
  induction x generalizing js u with
  | done => cases y; rfl
  | next _ _ a _ ih =>
    cases y with
    | next _ _ b tail =>
      obtain ⟨rfl,rfl⟩ := same a b
      exact congrArg (List.cons _) (ih tail)

open Darwin.Selected Darwin.InlineRead Darwin.ReadSearch Darwin.Call

def PathCost (b : ByteArray) (w : Word) (plan : List Nat) (total : Nat) : Prop :=
  ∃ s out k n, bootSelected b = some s ∧ track b w = some out ∧
    countedRequest s w k = some out ∧ Cost b out w plan n ∧ total = k+n

def observe (b : ByteArray) (w : Word) (k claim : Nat) : Option State := do
  let out ← track b w
  guard (checkLine out claim)
  let s ← bootSelected b
  let _ ← countedRequest s w k
  return out

theorem observe_sound {b : ByteArray} {w : Word} {k claim : Nat} {out : State}
    (ok : observe b w k claim = some out) :
    claim = sumOf w ∧ track b w = some out ∧
    ∃ s, bootSelected b = some s ∧ countedRequest s w k = some out := by
  simp [observe,guard,Option.bind_eq_some_iff] at ok
  obtain ⟨z,start,line,s,boot,⟨t,hit⟩,rfl⟩ := ok
  obtain ⟨_,_,_,_,_,_,_,s',boot',sum',_⟩ :=
    Darwin.FixtureImports.checked_sound (track_sound start).1
  have eq := Option.some.inj (boot'.symm.trans boot)
  subst s'
  have sameOut := Option.some.inj ((counted_sound hit).1.symm.trans sum')
  subst t
  refine ⟨?_,start,s,boot,hit⟩
  have copy := sum'
  simp [sumRequest,guard,Option.bind_eq_some_iff] at copy
  obtain ⟨_,_,correct⟩ := copy
  by_cases h : sumOf w = claim
  · exact h.symm
  · rw [false_claim_refused correct h] at line
    contradiction

def score (b : ByteArray) (out : State) (k : Nat) (plan : List Nat) :=
  (evaluate b out plan).map (k + ·)

theorem fixes {b : ByteArray} {w : Word} {k claim n : Nat} {out : State} {ns : List Nat}
    (start : observe b w k claim = some out) (hit : score b out k ns = some n) :
    PathCost b w ns n ∧ ∀ m, PathCost b w ns m → m = n := by
  obtain ⟨_,ok,s,boot,count⟩ := observe_sound start
  obtain ⟨v,pass,rfl⟩ := Option.map_eq_some_iff.mp hit
  have c := cost_sound ok pass
  refine ⟨⟨s,out,k,v,boot,ok,count,c,rfl⟩,?_⟩
  rintro _ ⟨a,z,j,m,b1,b2,h,rest,rfl⟩
  have eq := Option.some.inj (b1.symm.trans boot)
  subst a
  have eq := Option.some.inj (b2.symm.trans ok)
  subst z
  obtain ⟨_,u,cons,_,threshold⟩ := counted_sound count
  obtain ⟨_,u',cons',_,other⟩ := counted_sound h
  have eq := Option.some.inj (cons'.symm.trans cons)
  subst u'
  have atK := (other j).symm.trans (threshold j)
  have atF := (other k).symm.trans (threshold k)
  by_cases smaller : j < k
  · simp [smaller] at atF
  by_cases larger : k < j
  · simp [larger] at atK
  obtain ⟨ks,_,rfl,x,_⟩ := c
  obtain ⟨js,_,rfl,y,_⟩ := rest
  rw [unique x y]
  simp [show j = k by omega]

def saves (d : Nat) : Option Nat → Option Nat → Bool
  | some a, some b => decide (a = b+d)
  | _, _ => false

def paired (a b : ByteArray) (w : Word) (k j claim d : Nat) : Bool :=
  match observe a w k claim, observe b w j claim with
  | some x, some y => (schedules (lineBytes (sumOf w)).length).all fun ns =>
    saves d (score a x k ns) (score b y j ns)
  | _, _ => false

/-- Every positive split has a complete trace on both sides. For any two
such traces the proposed difference holds, and the requested decimal
number agrees with the sum of the input bytes. -/
theorem paired_sound {a b : ByteArray} {w : Word} {k j claim d : Nat}
    (ok : paired a b w k j claim d = true) :
    claim = sumOf w ∧ ∀ ns, Valid w ns →
      (∃ m n, PathCost a w ns m ∧ PathCost b w ns n) ∧
      ∀ m n, PathCost a w ns m → PathCost b w ns n → m = n+d := by
  unfold paired at ok
  cases left : observe a w k claim with
  | none => simp [left] at ok
  | some x =>
    cases right : observe b w j claim with
    | none => simp [left,right] at ok
    | some y =>
      simp only [left,right,List.all_eq_true] at ok
      refine ⟨(observe_sound left).1,?_⟩
      intro ns valid
      have row := ok ns ((mem_schedules ..).mpr valid)
      cases l : score a x k ns with
      | none => simp [l,saves] at row
      | some p =>
        cases r : score b y j ns with
        | none => simp [l,r,saves] at row
        | some q =>
          have diff : p = q+d := by simpa [l,r,saves] using row
          obtain ⟨old,u⟩ := fixes left l
          obtain ⟨new,v⟩ := fixes right r
          exact ⟨⟨p,q,old,new⟩,fun m n h g => by rw [u m h,v n g,diff]⟩

end Darwin.WriteCost
