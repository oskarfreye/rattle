-- SPDX-License-Identifier: Apache-2.0
import Darwin.FixtureImports
open A64 Darwin.Stream Darwin.StartupSearch Darwin.Selected Darwin.FixtureImports Darwin.EntryLayout
namespace Darwin.FixtureCalls

/-! Follow the file-sum example through the raw call words in the modeled image.
A matching target alone cannot show which slot supplied it. Require the load
and branch, and compare the eight present bytes at the load with initial memory.
This says nothing about dynamic linking or the implementation of the host. -/

def beforeRead : List Event → State → Option State
  | [], s => some s
  | e :: es, s => do
    let u ← seekBoundary (fun t => accepts t e) 32768 s
    beforeRead es (respond u e)

theorem resume {es : List Event} {s u t : State}
    (pre : beforeRead es s = some u) (last : seekBoundary atReadRequest 32768 u = some t) :
    driveUntil 32768 es s = some t := by
  induction es generalizing s with
  | nil =>
    simp [beforeRead] at pre
    subst s
    exact last
  | cons e es ih =>
    rw [beforeRead] at pre
    obtain ⟨v,hit,rest⟩ := Option.bind_eq_some_iff.mp pre
    simp [driveUntil,hit,ih rest]

def findLoad : Nat → State → Option State
  | 0, _ => none
  | n+1, s => if s.code s.pc.toNat == some 0xf9400210 && s.code (s.pc.toNat+4) == some 0xd63f0200 then some s else step s >>= findLoad n

theorem find_sound {s u : State} {n : Nat} (h : findLoad n s = some u) :
    ∃ k < n, run k s = some u := by
  induction n generalizing s with
  | zero => simp [findLoad] at h
  | succ n ih =>
    rw [findLoad] at h
    split at h
    · cases Option.some.inj h
      exact ⟨0,by omega,rfl⟩
    · obtain ⟨t,st,tail⟩ := Option.bind_eq_some_iff.mp h
      obtain ⟨k,lt,path⟩ := ih tail
      exact ⟨k+1,by omega,by simp [run,st,path]⟩

open Darwin.ReadSearch Darwin.InlineRead

def matchesSlot (b : ByteArray) (i : Nat) (l : State) : Bool :=
  let a := address b i
  (l.regs 16).toNat == a && present l a 8 &&
    (List.range 8).all fun j => l.mem (a+j) == (init b).mem (a+j)

/-- Search the executed path for the LDR X16 and BLR X16 pair. -/
def via (b : ByteArray) (i : Nat) (pc : Word) (fuel : Nat) (u : State) : Option State := do
  let l ← findLoad (fuel-2) u
  guard (matchesSlot b i l && l.code l.pc.toNat == some 0xf9400210)
  let m ← step l
  guard (m.code m.pc.toNat == some 0xd63f0200 && m.regs 16 == pc)
  let t ← step m
  guard (t.pc == pc && (t.code t.pc.toNat).isNone)
  return t

def Via (b : ByteArray) (i : Nat) (pc : Word) (fuel : Nat) (u t : State) : Prop :=
  ∃ k l m, k+2 < fuel ∧ run k u = some l ∧
    (l.regs 16).toNat = address b i ∧
    (∀ j < 8, (l.mem (address b i+j)).isSome ∧
      l.mem (address b i+j) = (init b).mem (address b i+j)) ∧
    l.code l.pc.toNat = some 0xf9400210 ∧ step l = some m ∧
    m.regs 16 = pc ∧ m.code m.pc.toNat = some 0xd63f0200 ∧
    step m = some t ∧ t.pc = pc ∧ t.code t.pc.toNat = none

theorem via_sound {b : ByteArray} {u t : State} {i n : Nat} {pc : Word}
    (h : via b i pc n u = some t) : Via b i pc n u t := by
  simp [via,guard,Option.bind_eq_some_iff] at h
  obtain ⟨l,found,⟨slot,ldr⟩,m,ld,⟨blr,reg⟩,br,target,miss⟩ := h
  simp only [matchesSlot,Bool.and_eq_true,beq_iff_eq] at slot
  obtain ⟨⟨addr,existsBytes⟩,same⟩ := slot
  obtain ⟨k,lt,path⟩ := find_sound found
  refine ⟨k,l,m,by omega,path,addr,?_,ldr,ld,reg,blr,br,target,miss⟩
  intro j hj
  exact ⟨present_at existsBytes j hj,eq_of_beq (List.all_eq_true.mp same j (List.mem_range.mpr hj))⟩

theorem seek {b : ByteArray} {u t : State} {i n : Nat} {pc : Word} {ok : State → Bool}
    (h : Via b i pc n u t) (good : ok t = true) : seekBoundary ok n u = some t := by
  obtain ⟨k,l,m,lt,path,_,_,_,ld,_,_,br,_,miss⟩ := h
  exact seek_complete lt (run_join path (show run 2 l = some t by simp [run,ld,br])) miss good

/-- Both searches start from the same state and stop at a missing fetch.
This identifies the slot witness with the existing buffer-preserving search. -/
theorem align {b : ByteArray} {u t v : State} {i n buf : Nat} {pc : Word} {ok : State → Bool}
    (h : Via b i pc n u t) (r : untilChecked buf ok n u = some v)
    (boundary : ∀ x, ok x = true → x.code x.pc.toNat = none) : t = v := by
  obtain ⟨⟨k,lt,path⟩,good,_⟩ := until_sound _ _ _ _ _ r
  have a := seek (ok := fun _ => true) h rfl
  have c := seek_complete (ok := fun _ => true) lt path (boundary _ good) rfl
  exact Option.some.inj (a.symm.trans c)

def index : Event → Nat
  | .mapping _ _ => 6
  | .signal => 94
  | .openFile => 4
  | .metadata => 11

def symbol : Event → String
  | .mapping _ _ => "_mmap"
  | .signal => "_signal"
  | .openFile => "_openat"
  | .metadata => "_fstat"

def target (e : Event) : Word := BitVec.ofNat 64 (raw (index e))

def startCalls (b : ByteArray) : List Event → State → Option State
  | [], s => some s
  | e :: es, s => do
    let t ← via b (index e) (target e) 32768 s
    guard (accepts t e)
    startCalls b es (respond t e)

inductive Started (b : ByteArray) : List Event → State → State → Prop where
  | done (s) : Started b [] s s
  | next {s t e es u} (binding : Bound b (index e) (target e) (symbol e))
      (call : Via b (index e) (target e) 32768 s t) (ok : accepts t e = true)
      (tail : Started b es (respond t e) u) : Started b (e::es) s u

theorem start_sound {b : ByteArray} {es : List Event} {s u : State}
    (valid : validateImports b = true) (h : startCalls b es s = some u) :
    beforeRead es s = some u ∧ Started b es s u := by
  induction es generalizing s with
  | nil =>
    simp [startCalls] at h
    subst s
    exact ⟨rfl,.done u⟩
  | cons e es ih =>
    simp [startCalls,guard,Option.bind_eq_some_iff] at h
    obtain ⟨t,hit,ok,tail⟩ := h
    have call := via_sound hit
    have stepOk := seek (ok := fun x => accepts x e) call ok
    obtain ⟨prev,rest⟩ := ih tail
    exact ⟨by simp [beforeRead,stepOk,prev],
      .next (bound valid (by cases e <;> simp only [target,index,symbol] <;> decide)) call ok rest⟩

def track (b : ByteArray) (w : Word) : Option State := do
  guard (header b && checkPrefix b && validateImports b)
  let u ← startCalls b (startup.map Prod.snd) (start b)
  let s ← via b 2 readTarget 32768 u
  guard (atReadRequest s)
  let buf := (s.regs 1).toNat
  let e ← via b 2 readTarget 1024 (pair s w)
  let c ← via b 5 closeTarget 1024 (reply e 0)
  let _ ← untilChecked buf (atEOF buf) 1024 (pair s w)
  let _ ← untilChecked buf atClose 1024 (reply e 0)
  let a ← one buf buf (reply c 0)
  let d ← one buf (buf+1) a
  let t ← via b 3 writeTarget 7136 d
  guard (callAt t writeTarget && checkLine t (sumOf w))
  return t

theorem track_sound {b : ByteArray} {w : Word} {t : State} (h : track b w = some t) :
    Darwin.FixtureImports.checked b w = some t ∧
    Bound b 2 readTarget Darwin.Rows.read.symbol ∧
    Bound b 5 closeTarget "_close" ∧ Bound b 3 writeTarget Darwin.Rows.write.symbol ∧
    ∃ u s e c d, Started b (startup.map Prod.snd) (start b) u ∧ beforeRead (startup.map Prod.snd) (start b) = some u ∧
      bootSelected b = some s ∧ Via b 2 readTarget 32768 u s ∧
      Via b 2 readTarget 1024 (pair s w) e ∧ atEOF (s.regs 1).toNat e = true ∧
      Via b 5 closeTarget 1024 (reply e 0) c ∧ atClose c = true ∧
      consume (s.regs 1).toNat (pair s w) = some d ∧ Via b 3 writeTarget 7136 d t ∧
      sumRequest s w = some t := by
  simp [track,guard,Option.bind_eq_some_iff] at h
  obtain ⟨⟨hd,cp,valid⟩,u,events,s,r,ready,e,eof,c,close,⟨y,hy⟩,⟨z,hz⟩,a,lo,d,hi,out,wr,line⟩ := h
  obtain ⟨pre,route⟩ := start_sound valid events
  have yr := align (via_sound eof) hy (fun _ ok => (of_decide_eq_true ok).2.1)
  have zr := align (via_sound close) hz (fun _ ok => (of_decide_eq_true ok).2.1)
  subst y
  subst z
  have drive := resume pre (seek (via_sound r) ready)
  have boot : bootSelected b = some s := by simp [bootSelected,hd,cp,guard,drive]
  have data : consume (s.regs 1).toNat (pair s w) = some d := by simp [consume,hy,hz,lo,hi]
  have last := seek (ok := fun x => callAt x writeTarget) (via_sound out) wr
  have sum : sumRequest s w = some t := by
    simp [sumRequest,ready,guard,toOutput,data,last,line]
  exact ⟨by simp [Darwin.FixtureImports.checked,valid,guard,boot,sum],
    bound valid (by decide),bound valid (by decide),bound valid (by decide),
    u,s,e,c,d,route,pre,boot,via_sound r,via_sound eof,(until_sound _ _ _ _ _ hy).2.1,
    via_sound close,(until_sound _ _ _ _ _ hz).2.1,data,via_sound out,sum⟩

open Darwin.WriteSearch Darwin.PositiveWrites

def nextSlot (ns : List Nat) := if ns.isEmpty then 0 else 3
def nextTarget (ns : List Nat) := if ns.isEmpty then exitTarget else writeTarget

def follow (b : ByteArray) : List Nat → State → Option State
  | [], s => some s
  | n::ns, s => do
    let u ← via b (nextSlot ns) (nextTarget ns) 2048 (reply s (BitVec.ofNat 64 n))
    follow b ns u

inductive Followed (b : ByteArray) : List Nat → State → State → Prop where
  | done (s : State) : Followed b [] s s
  | next {s u t : State} {n : Nat} {ns : List Nat}
      (hit : Via b (nextSlot ns) (nextTarget ns) 2048 (reply s (BitVec.ofNat 64 n)) u)
      (rest : Followed b ns u t) : Followed b (n::ns) s t

/-- Match each post-write boundary in the existing reply trace. -/
theorem same_end {b : ByteArray} {ns : List Nat} {s t v : State} {bs : List (BitVec 8)}
    (h : follow b ns s = some t) (old : dynamicFinish ns bs s = some v) :
    t = v ∧ Followed b ns s t := by
  induction ns generalizing s bs with
  | nil =>
    simp [follow] at h
    subst s
    rw [dynamicFinish] at old
    split at old
    · exact ⟨Option.some.inj old,.done t⟩
    · contradiction
  | cons n ns ih =>
    rw [follow] at h
    obtain ⟨u,viaOk,rest⟩ := Option.bind_eq_some_iff.mp h
    have hit := via_sound viaOk
    have found := seek (ok := fun _ => true) hit rfl
    rw [dynamicFinish] at old
    split at old
    · rw [found] at old
      obtain ⟨eq,tail⟩ := ih rest (bs := bs.drop n) old
      exact ⟨eq,.next hit tail⟩
    · contradiction

def finishVia (b : ByteArray) (plan : List Nat) (s : State) : Option State := do
  let _ ← follow b plan s
  observedDynamic plan s

/-- A successful slot check already reaches the boundary needed by
    dynamicFinish. Use that state instead of running the same steps twice. -/
def walkVia (b : ByteArray) : List Nat → List (BitVec 8) → State → Option State
  | [], bs, s => dynamicFinish [] bs s
  | n::ns, bs, s =>
    if writeReady n bs s then
      via b (nextSlot ns) (nextTarget ns) 2048 (reply s (BitVec.ofNat 64 n)) >>=
        walkVia b ns (bs.drop n)
    else none

theorem walkVia_eq (b : ByteArray) (ns : List Nat) (bs : List (BitVec 8)) (s : State) :
    walkVia b ns bs s = (follow b ns s >>= fun _ => dynamicFinish ns bs s) := by
  induction ns generalizing bs s with
  | nil => rfl
  | cons n ns ih =>
    rw [walkVia,follow,dynamicFinish]
    cases h : via b (nextSlot ns) (nextTarget ns) 2048 (reply s (BitVec.ofNat 64 n)) with
    | none => split <;> rfl
    | some u =>
      have found := seek (ok := fun _ => true) (via_sound h) rfl
      rw [found]
      split
      · exact ih (bs.drop n) u
      · simp

def finishOnce (b : ByteArray) (plan : List Nat) (s : State) : Option State :=
  if (s.regs 2).toNat ≤ 4 then walkVia b plan (snapshot s) s else none

/-- Keep the two checks separate in proofs. Compiled calls can share the walk
    because the entire result agrees, including failure. -/
@[csimp] theorem finishVia_eq : finishVia = finishOnce := by
  funext b plan s
  unfold finishOnce finishVia observedDynamic
  rw [walkVia_eq]
  cases follow b plan s <;> simp

theorem complete_via {b : ByteArray} {w : Word} {plan : List Nat} {s t : State}
    (startOk : track b w = some s) (h : finishVia b plan s = some t) :
    Bound b 0 exitTarget "_exit" ∧ Followed b plan s t ∧
    DynamicCompleted plan (lineBytes (sumOf w)) s t := by
  rw [finishVia] at h
  obtain ⟨v,path,runOk⟩ := Option.bind_eq_some_iff.mp h
  have checked := (track_sound startOk).1
  obtain ⟨_,_,_,bindings,_,_,_,_,_,_,_,_,req⟩ := checked_sound checked
  have complete := completeDynamic req runOk
  have exit := bindings 0 exitTarget "_exit" (by decide)
  unfold observedDynamic at runOk
  split at runOk
  · obtain ⟨eq,trace⟩ := same_end path runOk
    exact ⟨exit,eq ▸ trace,complete⟩
  · contradiction

def allPlans (b : ByteArray) (w : Word) (s : State) : Bool :=
  (schedules (lineBytes (sumOf w)).length).all fun ns => (finishVia b ns s).isSome

theorem all_sound {b : ByteArray} {w : Word} {s : State}
    (startOk : track b w = some s) (ok : allPlans b w s = true)
    (plan : List Nat) (total : plan.sum = (lineBytes (sumOf w)).length)
    (positive : ∀ n ∈ plan, 0 < n) :
    ∃ t, Bound b 0 exitTarget "_exit" ∧ Followed b plan s t ∧
      DynamicCompleted plan (lineBytes (sumOf w)) s t := by
  have hit := List.all_eq_true.mp ok plan ((mem_schedules plan _).mpr ⟨total,positive⟩)
  obtain ⟨t,pass⟩ := Option.isSome_iff_exists.mp hit
  exact ⟨t,complete_via startOk pass⟩

end Darwin.FixtureCalls
