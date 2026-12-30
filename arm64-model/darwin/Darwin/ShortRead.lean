-- SPDX-License-Identifier: Apache-2.0
import Darwin.InlineRead

namespace Darwin.ShortRead
open A64 Darwin.Stream Darwin.StartupSearch Darwin.Call Darwin.Write
open Darwin.InlineRead Darwin.PairSum

/-! Two positive one-byte replies to the Darwin file-sum program.
The second read should advance the buffer and reduce the capacity by one.
The transition to EOF and close reuses InlineRead.consume. -/

def oneByte (s : State) (x : BitVec 8) := reply (store s 0 (s.regs 1) (x.zeroExtend 64)) 1

def room (s : State) : Bool :=
  decide (s.sp.toNat % 16 = 0 ∧ 4096 ≤ s.sp.toNat ∧ s.sp.toNat ≤ (s.regs 1).toNat ∧
    (s.regs 1).toNat + 7 ≤ cell.toNat) &&
  present s (s.regs 1).toNat 7 && present s cell.toNat 4

/-- Require space for all seven bytes even though the reply supplies one. -/
theorem second_ready {s : State} (cap : (s.regs 2).toNat = 7) (h : room s = true) :
    ReadRequires privateCell 4096 s cell := by
  simp only [room,Bool.and_eq_true,decide_eq_true_eq] at h
  obtain ⟨⟨⟨align,space,above,below⟩,buf⟩,err⟩ := h
  refine ⟨⟨align,space⟩,?_,?_,by decide,?_⟩
  · omega
  · intro a inside
    simp only [inBuffer,cap] at inside
    have mem := present_at buf (a - (s.regs 1).toNat) (by omega)
    rw [Nat.add_sub_of_le inside.1] at mem
    exact ⟨mem,fun bad => (by unfold privateCell at bad; omega),Or.inr (by omega)⟩
  · intro i hi
    exact ⟨by unfold privateCell; omega,present_at err i hi⟩

theorem one_return (s : State) (x : BitVec 8) (len : 1 ≤ (s.regs 2).toNat)
    (pre : ReadRequires privateCell 4096 s cell) :
    ReadReturn privateCell 4096 107 s (oneByte s x) cell (.ok 1 [[x]]) := by
  have fits := pre.fits
  have bound : (s.regs 1).toNat + 1 ≤ 2^64 := by omega
  have keep : ∀ a, (s.mem a).isSome → ((oneByte s x).mem a).isSome := by
    intro a was
    simp only [oneByte,reply,store]
    split
    · rfl
    · exact was
  refine ⟨?_,fun a ha => keep a (pre.destination a ha).1,
    fun i hi => keep _ (pre.errnoCell i hi).2⟩
  refine ⟨rfl,rfl,saves (store s 0 (s.regs 1) (x.zeroExtend 64)) 1,rfl,?_,?_⟩
  · intro a _ _ outside
    have no : ¬ ((s.regs 1).toNat ≤ a ∧ a < (s.regs 1).toNat + (s.regs 2).toNat) :=
      fun hit => outside ⟨_,List.mem_singleton_self _,hit⟩
    exact store_outside s 0 (s.regs 1) (x.zeroExtend 64) a bound
      (show a < (s.regs 1).toNat ∨ (s.regs 1).toNat + 1 ≤ a by omega)
  · refine ⟨⟨len,trivial⟩,⟨rfl,len,?_⟩,by decide,rfl⟩
    intro i hi
    change i < 1 at hi
    change (store s 0 (s.regs 1) (x.zeroExtend 64)).mem ((s.regs 1).toNat+i) = _
    rw [store_byte s 0 (s.regs 1) (x.zeroExtend 64) i bound hi]
    have : i = 0 := by omega
    subst i
    simp
    exact (by decide : ∀ y : BitVec 8, (y.setWidth 64).extractLsb' 0 8 = y) x

def nextRead (s e : State) : Bool :=
  callAt e readTarget && e.regs 0 == 3 &&
    (e.regs 1).toNat == (s.regs 1).toNat + 1 && (e.regs 2).toNat == 7 && room e

def splitInput (s : State) (a b : BitVec 8) : Option State := do
  guard (atReadRequest s)
  let p := (s.regs 1).toNat
  let e ← seekBoundary (nextRead s) 4096 (oneByte s a)
  let r := oneByte e b
  guard (r.mem p == some a && r.mem (p+1) == some b)
  let u ← consume p r
  let t ← seekBoundary (fun v => callAt v writeTarget) 7136 u
  guard (checkLine t (a.toNat+b.toNat))
  return t

/-- Conditional on a successful replay, both short reads meet the read
contract. Execution reaches a write request for the sum of their bytes.
EOF and close are scripted. The trace ends before the write reply. -/
theorem split_sound {s t : State} {a b : BitVec 8}
    (pass : splitInput s a b = some t) :
    let p := (s.regs 1).toNat
    atReadRequest s = true ∧
    ReadRequires privateCell 4096 s cell ∧
    ReadReturn privateCell 4096 107 s (oneByte s a) cell (.ok 1 [[a]]) ∧
    ∃ e u, (∃ k < 4096, run k (oneByte s a) = some e) ∧ nextRead s e = true ∧
      ReadRequires privateCell 4096 e cell ∧
      ReadReturn privateCell 4096 107 e (oneByte e b) cell (.ok 1 [[b]]) ∧
      Moves p (oneByte e b) u ∧ u.mem p = some a ∧ u.mem (p+1) = some b ∧
      (∃ k < 7136, run k u = some t) ∧ callAt t writeTarget = true ∧
      request t (lineBytes (a.toNat+b.toNat)) := by
  simp [splitInput,guard,Option.bind_eq_some_iff] at pass
  obtain ⟨ok,e,first,⟨lo,hi⟩,u,feed,last,line⟩ := pass
  obtain ⟨j,jlt,run1,_,next⟩ := seek_sound _ _ _ _ first
  obtain ⟨k,lt,path,_,call⟩ := seek_sound _ _ _ _ last
  have ready := ok
  have ready2 := next
  simp [atReadRequest] at ready
  simp [nextRead] at ready2
  have pre := read_ready s ready.1.2 ready.2
  have pre2 := second_ready ready2.1.2 ready2.2
  have moves := consume_sound feed
  refine ⟨ok,pre,one_return s a (by rw [ready.1.2]; decide) pre,e,u,⟨j,jlt,run1⟩,next,
    pre2,one_return e b (by rw [ready2.1.2]; decide) pre2,moves,?_,?_,⟨k,lt,path⟩,call,line_sound line⟩
  · obtain ⟨_,_,_,_,_,_,_,_,_,keep⟩ := moves
    exact (keep 0 (by decide)).trans lo
  · obtain ⟨_,_,_,_,_,_,_,_,_,keep⟩ := moves
    exact (keep 1 (by decide)).trans hi

end Darwin.ShortRead
