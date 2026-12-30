-- SPDX-License-Identifier: Apache-2.0
import Darwin.ReadAdd
open A64 Darwin.Call Darwin.Stream Darwin.InlineRead Darwin.InlineAdd
namespace Darwin.ReadWrite

def takes (op : Instr) (s : State) : Option State := do
  guard ((s.code s.pc.toNat >>= decode) == some op)
  step s

theorem took {s t : State} {i : Instr} (ok : takes i s = some t) :
    step s = some t ∧ exec s i = t := by
  simp [takes,guard,Option.bind_eq_some_iff] at ok
  obtain ⟨⟨w,hw,d⟩,st⟩ := ok
  exact ⟨st,by simp [step,hw,d] at st; exact st.2⟩

theorem trim (x : Word) (h : x.toNat ≤ 510) : bitfield false x 0 15 = x := by
  apply BitVec.eq_of_toNat_eq
  simp [bitfield,BitVec.toNat_ushiftRight,BitVec.toNat_shiftLeft]
  omega

/-- Depths below FP in bytes. The eight-byte pointer fits below FP and
    its negative offset fits signed imm9. The two result bytes end before
    the pointer. The caller supplies this layout for the selected image. -/
structure Layout where
  depth : Nat
  result : Nat
  complete : 8 ≤ depth
  encodable : depth ≤ 256
  separate : depth + 2 ≤ result

namespace Layout
variable (l : Layout)
def imm := 512 - l.depth

def slot (s : State) := (s.regs 29).toNat - l.depth
def target (s : State) := (s.regs 29).toNat - l.result

def framed (s : State) (ptr : Word) : Bool :=
  decide (s.sp.toNat + l.result ≤ (s.regs 29).toNat ∧ ptr.toNat = target l s) &&
  present s (slot l s) 8

def FrameSlot (s : State) (addr : Nat) : Prop :=
  s.sp.toNat ≤ addr ∧ addr = target l s ∧ addr + 2 ≤ slot l s ∧
  slot l s + 8 ≤ (s.regs 29).toNat ∧
  (∀ j < 8, (s.mem (slot l s+j)).isSome) ∧
  (load s 3 (dataAddress s 29 (signedImm 9 (imm l)))).toNat = addr

theorem slot_address {s : State} {addr : Nat} (h : FrameSlot l s addr) :
    (dataAddress s 29 (signedImm 9 (imm l))).toNat = slot l s := by
  obtain ⟨lo,eq,_,_,_,_⟩ := h
  unfold target at eq
  unfold slot at *
  have low := l.complete
  have high := l.encodable
  have sep := l.separate
  have off : signedImm 9 (imm l) = -BitVec.ofNat 64 l.depth := by
    unfold signedImm imm
    rw [show 1 <<< (9 - 1) = (256 : Nat) by decide, if_neg (by omega), show 1 <<< 9 = (512 : Nat) by decide]
    rw [show 512 - (512 - l.depth) = l.depth by omega]
  rw [off]
  change ((s.regs 29) + (-BitVec.ofNat 64 l.depth)).toNat = _
  rw [BitVec.toNat_add,BitVec.toNat_neg,BitVec.toNat_ofNat,Nat.mod_eq_of_lt (by omega : l.depth < 2^64)]
  omega

theorem mapped_pointer {s : State} {addr : Nat} (h : FrameSlot l s addr) (i : Nat) (hi : i < 8) :
    let p := dataAddress s 29 (signedImm 9 (imm l)) + BitVec.ofNat 64 i
    p.toNat = slot l s + i ∧ s.mem p.toNat = some (readByte s p) := by
  have start := slot_address l h
  obtain ⟨_,_,_,bound,bytes,_⟩ := h
  have pos : (dataAddress s 29 (signedImm 9 (imm l)) + BitVec.ofNat 64 i).toNat = slot l s+i := by
    rw [BitVec.toNat_add, start, BitVec.toNat_ofNat, Nat.mod_eq_of_lt (by omega : i < 2^64)]
    exact Nat.mod_eq_of_lt (by omega)
  refine ⟨pos,?_⟩
  have hit := bytes i hi
  unfold readByte
  rw [pos]
  cases e : s.mem (slot l s+i) with
  | none => simp [e] at hit
  | some => rfl

theorem pointer_preserved {s u : State} {addr : Nat} (h : FrameSlot l s addr)
    (frame : ∀ i, i < addr ∨ addr+2 ≤ i → u.mem i = s.mem i) (i : Nat) (hi : i < 8) :
    let p := dataAddress s 29 (signedImm 9 (imm l)) + BitVec.ofNat 64 i
    u.mem (slot l s+i) = some (readByte s p) := by
  obtain ⟨eq,byte⟩ := mapped_pointer l h i hi
  rw [eq] at byte
  have disjoint := h.2.2.1
  rw [frame _ (Or.inr (by omega))]
  exact byte

def spill (s : State) : Option State := do
  let a ← takes (.ubfm 0 0 0 15) s
  let b ← takes (.orrReg 17 31 0 0) a
  let c ← takes (.ldur 3 10 29 (imm l)) b
  guard (framed l s (c.regs 10))
  takes (.strPart 1 0 10 0) c

theorem spill_sound {s t : State} (ok : spill l s = some t) (small : (s.regs 0).toNat ≤ 510) :
    run 4 s = some t ∧
    ∃ addr : Word, FrameSlot l s addr.toNat ∧ addr.toNat + 2 ≤ 2^64 ∧
      (∀ i, i < addr.toNat ∨ addr.toNat + 2 ≤ i → t.mem i = s.mem i) ∧
      ∀ j < 2, t.mem (addr.toNat+j) = some ((s.regs 0).extractLsb' (8*j) 8) := by
  simp [spill,guard,Option.bind_eq_some_iff] at ok
  obtain ⟨a,pa,b,pb,c,pc,frame,last⟩ := ok
  simp only [framed,Bool.and_eq_true,decide_eq_true_eq] at frame
  obtain ⟨⟨space,addr⟩,presentSlot⟩ := frame
  obtain ⟨sa,ea⟩ := took pa
  obtain ⟨sb,eb⟩ := took pb
  obtain ⟨sc,ec⟩ := took pc
  obtain ⟨st,et⟩ := took last
  have v : c.regs 0 = s.regs 0 := by
    rw [←ec,←eb,←ea]
    exact trim _ small
  have sep := l.separate
  have low := l.complete
  refine ⟨by simp [run,sa,sb,sc,st],c.regs 10,?_,?_,?_,?_⟩
  · refine ⟨by rw [addr]; unfold target; omega,addr,?_,?_,present_at presentSlot,?_⟩
    · rw [addr]; unfold target slot; omega
    · unfold slot; omega
    · rw [←ec,←eb,←ea]
      rfl
  · rw [addr]; unfold target; omega
  all_goals have fit : (c.regs 10).toNat + 2 ≤ 2^64 := by rw [addr]; unfold target; omega
  · intro i outside
    rw [←et]
    change (store (nextPc c) 1 (c.regs 10 + 0) (c.regs 0)).mem i = _
    rw [show c.regs 10 + 0 = c.regs 10 by simp]
    rw [store_outside _ 1 (c.regs 10) _ i (show (c.regs 10).toNat + 2 ≤ 2^64 by omega) outside]
    rw [←ec,←eb,←ea]
    rfl
  intro j hj
  rw [←et,←v]
  change (store (nextPc c) 1 (c.regs 10 + 0) (c.regs 0)).mem _ = _
  rw [show c.regs 10 + 0 = c.regs 10 by simp]
  exact store_byte _ 1 (c.regs 10) _ j (show (c.regs 10).toNat + 2 ≤ 2^64 by omega) hj

def readSpill (s : State) (w : Word) : Option State := do
  let t ← readAdd s w
  spill l t

theorem read_spill_sound {s u : State} {w : Word} (ok : readSpill l s w = some u) :
    atReadRequest s = true ∧
    ∃ t addr, readAdd s w = some t ∧ (t.regs 0).toNat = sumOf w ∧
      run 4 t = some u ∧ FrameSlot l t addr ∧ addr + 2 ≤ 2^64 ∧
      (∀ i, i < addr ∨ addr + 2 ≤ i → u.mem i = t.mem i) ∧
      (∀ j < 2, u.mem (addr+j) = some ((BitVec.ofNat 64 (sumOf w)).extractLsb' (8*j) 8)) ∧
      (∀ i < 8, let p := dataAddress t 29 (signedImm 9 (imm l)) + BitVec.ofNat 64 i
                t.mem (slot l t+i) = some (readByte t p) ∧ u.mem (slot l t+i) = t.mem (slot l t+i)) := by
  obtain ⟨t,read,stored⟩ := Option.bind_eq_some_iff.mp ok
  obtain ⟨ready,_,_,sum⟩ := read_add_sound read
  have small : (t.regs 0).toNat ≤ 510 := by rw [sum]; unfold sumOf; omega
  obtain ⟨four,a,h,fit,frame,bytes⟩ := spill_sound l stored small
  have val : BitVec.ofNat 64 (sumOf w) = t.regs 0 := by rw [←sum]; simp
  rw [val]
  refine ⟨ready,t,a.toNat,read,sum,four,h,fit,frame,bytes,?_⟩
  intro i hi
  obtain ⟨eq,byte⟩ := mapped_pointer l h i hi
  rw [eq] at byte
  exact ⟨byte,(pointer_preserved l h frame i hi).trans byte.symm⟩

-- Before and after the optimized frame change in #997.
def original : Layout := ⟨112,4080,by decide,by decide,by decide⟩
def shared : Layout := ⟨96,864,by decide,by decide,by decide⟩

/-- A single four-instruction replay cannot justify two different layouts. -/
theorem unique {x y : Layout} {s u v : State}
    (h : spill x s = some u) (k : spill y s = some v) : x = y ∧ u = v := by
  have eq : x = y := by
    simp [spill,guard,Option.bind_eq_some_iff] at h k
    obtain ⟨a,ha,b,hb,c,hc,hf,_⟩ := h
    obtain ⟨a',ha',b',hb',c',hc',hf',_⟩ := k
    have aa := Option.some.inj (ha.symm.trans ha')
    subst a'
    have bb := Option.some.inj (hb.symm.trans hb')
    subst b'
    have cc := Option.some.inj ((took hc).1.symm.trans (took hc').1)
    subst c'
    have op : imm x = imm y := by
      simp [takes,guard,Option.bind_eq_some_iff] at hc hc'
      obtain ⟨⟨r,hr,dr⟩,_⟩ := hc
      obtain ⟨⟨r',hr',dr'⟩,_⟩ := hc'
      have rr := Option.some.inj (hr.symm.trans hr')
      subst r'
      have d := Option.some.inj (dr.symm.trans dr')
      injection d
    have dep : x.depth = y.depth := by
      have left := x.encodable
      have right := y.encodable
      unfold imm at op
      omega
    have bounds (l : Layout) (ok : framed l s (c.regs 10) = true) :
        s.sp.toNat + l.result ≤ (s.regs 29).toNat ∧
        (c.regs 10).toNat = (s.regs 29).toNat - l.result := by
      simp only [framed,Bool.and_eq_true,decide_eq_true_eq] at ok
      exact ok.1
    obtain ⟨lx,ex⟩ := bounds x hf
    obtain ⟨ly,ey⟩ := bounds y hf'
    have res : x.result = y.result := by omega
    cases x
    cases y
    simp only [Layout.mk.injEq]
    exact ⟨dep,res⟩
  subst y
  exact ⟨rfl, Option.some.inj (h.symm.trans k)⟩

theorem unique_read {x y : Layout} {s u v : State} {w : Word}
    (h : readSpill x s w = some u) (k : readSpill y s w = some v) : x = y ∧ u = v := by
  obtain ⟨a,ha,hx⟩ := Option.bind_eq_some_iff.mp h
  obtain ⟨b,hb,hy⟩ := Option.bind_eq_some_iff.mp k
  have ab := Option.some.inj (ha.symm.trans hb)
  subst b
  exact unique hx hy

end Layout

-- Keep the original checker pinned to its original frame.
def slot := Layout.slot Layout.original
def target := Layout.target Layout.original
def framed := Layout.framed Layout.original
def FrameSlot := Layout.FrameSlot Layout.original

theorem slot_address {s : State} {addr : Nat} (h : FrameSlot s addr) :
    (dataAddress s 29 (signedImm 9 400)).toNat = slot s :=
  Layout.slot_address Layout.original h


theorem mapped_pointer {s : State} {addr : Nat} (h : FrameSlot s addr) (i : Nat) (hi : i < 8) :
    let p := dataAddress s 29 (signedImm 9 400) + BitVec.ofNat 64 i
    p.toNat = slot s + i ∧ s.mem p.toNat = some (readByte s p) :=
  Layout.mapped_pointer Layout.original h i hi


theorem pointer_preserved {s u : State} {addr : Nat} (h : FrameSlot s addr)
    (frame : ∀ i, i < addr ∨ addr+2 ≤ i → u.mem i = s.mem i) (i : Nat) (hi : i < 8) :
    let p := dataAddress s 29 (signedImm 9 400) + BitVec.ofNat 64 i
    u.mem (slot s+i) = some (readByte s p) :=
  Layout.pointer_preserved Layout.original h frame i hi

def spill := Layout.spill Layout.original

theorem spill_sound {s t : State} (ok : spill s = some t) (small : (s.regs 0).toNat ≤ 510) :
    run 4 s = some t ∧
    ∃ addr : Word, FrameSlot s addr.toNat ∧ addr.toNat + 2 ≤ 2^64 ∧
      (∀ i, i < addr.toNat ∨ addr.toNat + 2 ≤ i → t.mem i = s.mem i) ∧
      ∀ j < 2, t.mem (addr.toNat+j) = some ((s.regs 0).extractLsb' (8*j) 8) :=
  Layout.spill_sound Layout.original ok small

def readSpill := Layout.readSpill Layout.original

theorem read_spill_sound {s u : State} {w : Word} (ok : readSpill s w = some u) :
    atReadRequest s = true ∧
    ∃ t addr, readAdd s w = some t ∧ (t.regs 0).toNat = sumOf w ∧
      run 4 t = some u ∧ FrameSlot t addr ∧ addr + 2 ≤ 2^64 ∧
      (∀ i, i < addr ∨ addr + 2 ≤ i → u.mem i = t.mem i) ∧
      (∀ j < 2, u.mem (addr+j) = some ((BitVec.ofNat 64 (sumOf w)).extractLsb' (8*j) 8)) ∧
      (∀ i < 8, let p := dataAddress t 29 (signedImm 9 400) + BitVec.ofNat 64 i
                t.mem (slot t+i) = some (readByte t p) ∧ u.mem (slot t+i) = t.mem (slot t+i)) :=
  Layout.read_spill_sound Layout.original ok

end Darwin.ReadWrite
