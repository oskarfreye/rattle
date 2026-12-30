-- SPDX-License-Identifier: Apache-2.0
import Darwin.EntrySearch
import Darwin.ThroughMain

namespace Darwin.Selected

/-! Check two file-sum layouts. The recorded entry, the immediate loads in the
startup prefix, and both replays refer to the same image. The fixed command
positions and the host replies belong to this Darwin example. -/

open A64 Darwin.Stream Darwin.StartupSearch Darwin.EntryLayout
open Darwin.PositiveWrites Darwin.ReadSearch Darwin.WriteSearch Darwin.Call Darwin.PairSum Darwin.Write

/-- Select the entry in the modeled text window using the fixed LC_MAIN command position. -/
def offset (b : ByteArray) := field b 0x2c0 8
def start (b : ByteArray) : State := { init b with pc := BitVec.ofNat 64 (base+offset b) }

def header (b : ByteArray) : Bool :=
  decide (field b 0 4 = 0xfeedfacf ∧ field b 4 4 = 0x100000c ∧
    field b 0x2b8 4 = 0x80000028 ∧ field b 0x2bc 4 = 24 ∧
    0xc000 ≤ offset b ∧ offset b % 4 = 0 ∧ offset b + 24 ≤ 0x2c000 ∧
    offset b + 24 ≤ b.size)

def checkPrefix (b : ByteArray) : Bool :=
  let e := offset b
  let lo := e % 65536
  let hi := e / 65536
  let x := BitVec.ofNat 32 (field b (e+4) 4)
  let y := BitVec.ofNat 32 (field b (e+8) 4)
  prefixMatches (start b).code (start b).pc (Startup.words x y) &&
    decide (decode x = some (.movZ 9 lo 0) ∧ decode y = some (.movK 9 hi 1) ∧
      ((BitVec.ofNat 64 (lo &&& 0xffff) <<< 0) &&& ~~~(0xffff#64 <<< 16)) |||
      (BitVec.ofNat 64 (hi &&& 0xffff) <<< 16) = BitVec.ofNat 64 e)

theorem entry {b : ByteArray} (ok : checkPrefix b = true) :
    Startup.Result (start b) (BitVec.ofNat 64 (offset b)) := by
  simp only [checkPrefix, Bool.and_eq_true, decide_eq_true_eq] at ok
  obtain ⟨loaded,lo,hi,imm⟩ := ok
  exact Startup.startup_prefix _ _ _ _ _ _ (matches_loaded _ _ _ loaded) lo hi imm

def bootSelected (b : ByteArray) : Option State := do
  guard (header b && checkPrefix b)
  driveUntil 32768 (startup.map Prod.snd) (start b)

/-- Replay the complete read and every positive write schedule from the selected entry. -/
def checkValue (value : Word → Nat) (b : ByteArray) (w : Word) : Bool :=
  match bootSelected b with
  | none => false
  | some s =>
    match readToWrite s w with
    | none => false
    | some t =>
      checkLine t (value w) &&
        (schedules (lineBytes (value w)).length).all fun plan =>
          (observedDynamic plan t).isSome

def check (b : ByteArray) (w : Word) := checkValue sumOf b w

theorem value_sound {value : Word → Nat} {b : ByteArray} {w : Word} (ok : checkValue value b w = true)
    (plan : List Nat) (sum : plan.sum = (lineBytes (value w)).length)
    (pos : ∀ n ∈ plan, 0 < n) :
    header b = true ∧ ∃ t, TraceValue value ExactRequests ReadMoves 7136
      (Path 32768 (startup.map Prod.snd)) (start b) (BitVec.ofNat 64 (offset b)) w plan t := by
  unfold checkValue at ok
  split at ok
  · contradiction
  · rename_i s bootHit
    split at ok
    · contradiction
    · rename_i u writeOk
      simp only [Bool.and_eq_true] at ok
      obtain ⟨good,all⟩ := ok
      have hit := List.all_eq_true.mp all plan ((mem_schedules ..).mpr ⟨sum,pos⟩)
      obtain ⟨last,exitOk⟩ := Option.isSome_iff_exists.mp hit
      simp [bootSelected,guard,Option.bind_eq_some_iff] at bootHit
      obtain ⟨⟨hdr,pre⟩,h⟩ := bootHit
      have path := drive_sound _ _ _ _ h
      refine ⟨hdr,last,trace_value (value := value) (entry pre) path (reaches_read path) (write_sound writeOk) good ?_⟩
      intro req
      refine ⟨completeDynamic req exitOk,?_⟩
      intro prior n ns eq
      subst plan
      unfold observedDynamic at exitOk
      split at exitOk
      · rw [exact_snapshot req] at exitOk
        exact suffix_request prior exitOk
      · cases exitOk

open Darwin.EntryPath Darwin.EntryStores Darwin.ThroughMain

theorem sound {b : ByteArray} {w : Word} (ok : check b w = true)
    (plan : List Nat) (sum : plan.sum = (lineBytes (sumOf w)).length)
    (pos : ∀ n ∈ plan, 0 < n) :
    header b = true ∧ ∃ t, TraceFrom ExactRequests ReadMoves 7136
      (Path 32768 (startup.map Prod.snd)) (start b) (BitVec.ofNat 64 (offset b)) w plan t :=
  value_sound (value := sumOf) ok plan sum pos

def selectedLayout (b : ByteArray) := layoutAt (Darwin.Selected.offset b) b

def delta (b : ByteArray) := BitVec.ofNat 64 (Darwin.Selected.offset b)
abbrev landed (b : ByteArray) (s t : State) : Prop :=
  s.pc = BitVec.ofNat 64 base + delta b ∧
  (t.code t.pc.toNat = some 0xd10f83e9 ∨ t.code t.pc.toNat = some 0xd11083e9) ∧
  0x1e00000 ≤ s.sp.toNat ∧
  t.pc = s.pc - delta b + 0xc000 ∧ t.regs 30 = s.pc + 560 ∧
  t.regs 27 = s.pc - delta b ∧ t.sp = s.sp ∧ t.sp.toNat % 16 = 0 ∧
  t.regs 26 = 0 ∧ t.regs 29 = 0 ∧ t.regs 28 = s.sp - 0x1e00000

/-- Inspect the six stores separately so matching final bytes cannot replace a store. -/
def replayEntry (b : ByteArray) : Option State := do
  let s := start b
  guard (selectedLayout b)
  let p ← run 6 s
  let m ← seekBoundary (fun x => accepts x (.mapping 44 0x220000000)) 32762 p
  let sig ← Darwin.EntryStores.scan (base+Darwin.Selected.offset b) (base+bounds b) 0 (reply m 0x220000000) sites
  guard (accepts sig .signal)
  let t ← run 8 (reply sig 0)
  guard (checkBytes t (base + bounds b) (expected.flatMap bytes))
  guard (checkBytes t 0x220000000 contents)
  if decide (landed b s t) then some t else none

def viaMain (b : ByteArray) (s t : State) : Prop :=
  ∃ k < 32762, ∃ m sig main alloc,
    run (6+k) s = some m ∧ accepts m (.mapping 44 0x220000000) = true ∧
    (∀ i : Fin 6, ∃ p ∈ sites, p.slot = i.val ∧ expected[i.val]? = some p.value ∧
      WritesOnly (reply m 0x220000000) (base+bounds b) p) ∧
    run 69 (reply m 0x220000000) = some sig ∧ accepts sig .signal = true ∧
    run 8 (reply sig 0) = some main ∧ landed b s main ∧
    hasBytes main (base+bounds b) (expected.flatMap bytes) ∧
    hasBytes main 0x220000000 contents ∧
    ∃ r, 8+r < 32768 ∧ run r main = some alloc ∧
      accepts alloc (.mapping 2104 0x221000000) = true ∧
      Path 32768 rest (reply alloc 0x221000000) t

/-- Both runs must encounter the same calls. Consume those calls before splitting at main. -/
theorem splice {b : ByteArray} {u t : State}
    (hit : replayEntry b = some u)
    (path : Path 32768 (startup.map Prod.snd) (start b) t) :
    selectedLayout b = true ∧ viaMain b (start b) t := by
  simp [replayEntry,guard,Option.bind_eq_some_iff] at hit
  obtain ⟨layoutOK,p,six,m,seek,sig,copy,ok,last,enter,tableOK,dataOK,main,rfl⟩ := hit
  obtain ⟨n,room,pathTo,_,acc⟩ := seek_sound _ _ _ _ seek
  have steps := run_join six pathTo
  rw [scan_eq _ _ 0 _ sites (by decide)] at copy
  split at copy
  case isFalse => cases copy
  rename_i walked
  have slots : ∀ i : Fin 6, ∃ p ∈ sites, p.slot = i.val ∧ expected[i.val]? = some p.value ∧
        WritesOnly (reply m 0x220000000) (base+bounds b) p := by
    have valid := of_decide_eq_true (show decide _ = true from layoutOK)
    have limit : base + bounds b + 48 ≤ 2^64 := by unfold bounds; omega
    have all := fun q h => effects h (walk_sound (n:=0) (by rfl) walked q h)
    exact EntrySearch.slots_of_writes limit all
  have one := consume path (k:=6+n) (by omega) steps acc
  have two := consume one (k:=69) (by decide) copy ok
  cases two with
  | @next e es start alloc last k lt runTo req afterCall =>
    have missing : alloc.code alloc.pc.toNat = none := by
      simp [accepts,callAt] at req
      exact req.1.1.1.1.1.1.1.2
    obtain ⟨r,eq,tail⟩ := split_call enter runTo missing
    exact ⟨layoutOK,n,room,m,sig,_,alloc,steps,acc,slots,copy,ok,enter,main,checkBytes_sound tableOK,checkBytes_sound dataOK,
      r,by omega,tail,req,afterCall⟩

def combinedValue (value : Word → Nat) (b : ByteArray) (w : Word) :=
  (replayEntry b).isSome && checkValue value b w

def combined (b : ByteArray) (w : Word) := combinedValue sumOf b w

theorem combined_value_sound {value : Word → Nat} {b : ByteArray} {w : Word} (pass : combinedValue value b w = true)
    (plan : List Nat) (sum : plan.sum = (lineBytes (value w)).length)
    (pos : ∀ n ∈ plan, 0 < n) :
    header b = true ∧ selectedLayout b = true ∧
      ∃ t, TraceValue value ExactRequests ReadMoves 7136 (viaMain b) (start b) (delta b) w plan t := by
  obtain ⟨someEntry,ok⟩ := Bool.and_eq_true_iff.mp pass
  obtain ⟨u,hit⟩ := Option.isSome_iff_exists.mp someEntry
  obtain ⟨hdr,t,s,src,v,pre,path,rest⟩ := value_sound ok plan sum pos
  obtain ⟨layoutOK,route⟩ := splice hit path
  exact ⟨hdr,layoutOK,t,s,src,v,pre,route,rest⟩

theorem combined_sound {b : ByteArray} {w : Word} (pass : combined b w = true)
    (plan : List Nat) (sum : plan.sum = (lineBytes (sumOf w)).length)
    (pos : ∀ n ∈ plan, 0 < n) :
    header b = true ∧ selectedLayout b = true ∧
      ∃ t, TraceFrom ExactRequests ReadMoves 7136 (viaMain b) (start b) (delta b) w plan t :=
  combined_value_sound (value := sumOf) pass plan sum pos

end Darwin.Selected
