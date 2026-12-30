-- SPDX-License-Identifier: Apache-2.0
import Darwin.InlineAdd
open A64 Darwin.Call Darwin.Stream Darwin.InlineRead Darwin.ReadSearch
namespace Darwin.InlineAdd

/-- X9 must move to X20 immediately. After that allow only instructions
    that leave X20 alone, including the loads and stores in the gap. -/
def carries (saved : Bool) (i : Instr) : Bool :=
  if !saved then i == .orrReg 20 31 9 0 else
  match i with
  | .orrReg d .. | .movZ d .. | .movK d .. | .subsReg d .. | .addReg d ..
  | .ldr d .. | .ldur _ d .. => d != 20
  | .str .. | .bCond .. => true
  | _ => false

private theorem other (s : State) (d : Fin 32) (v : Word) (h : d ≠ 20) :
    (writeReg s d v).regs 20 = s.regs 20 := by
  unfold writeReg
  split <;> simp [Ne.symm h]

theorem carries_sound {saved : Bool} {i : Instr} {s : State} (ok : carries saved i = true) :
    (exec s i).regs 20 = s.regs (if saved then 20 else 9) := by
  cases saved with
  | false =>
    simp [carries] at ok
    subst i
    change (0 : Word) ||| (s.regs 9 <<< 0) = s.regs 9
    simp
  | true =>
    cases i <;> simp [carries] at ok <;> try contradiction
    all_goals simp only [exec,if_true]
    all_goals try rw [other _ _ _ ok]; rfl
    all_goals first | rfl | (split <;> rfl)

/-- Stop at the same first load as untilChecked. Never skip an early hit. -/
def between (buf : Nat) : Nat → Bool → State → Option State
  | 0, _, _ => none
  | n+1, saved, s =>
    if byteLoad (buf+1) s then if saved then some s else none
    else do
      guard (checked buf 2 s)
      let word ← s.code s.pc.toNat
      let i ← decode word
      guard (carries saved i)
      let t ← step s
      between buf n true t

theorem between_sound {buf n : Nat} {saved : Bool} {s t : State}
    (ok : between buf n saved s = some t) :
    untilChecked buf (byteLoad (buf+1)) n s = some t ∧
    t.regs 20 = s.regs (if saved then 20 else 9) := by
  induction n generalizing s saved with
  | zero => simp [between] at ok
  | succ n ih =>
    cases stop : byteLoad (buf+1) s with
    | true =>
      simp [between,stop] at ok
      obtain ⟨rfl,rfl⟩ := ok
      simp [untilChecked,stop]
    | false =>
      simp [between,stop,guard,Option.bind_eq_some_iff] at ok
      obtain ⟨safe,word,code,i,dec,copy,u,st,next⟩ := ok
      have eq : exec s i = u := by
        simp [step,code,dec] at st
        exact st.2
      subst u
      obtain ⟨hit,kept⟩ := ih next
      exact ⟨by simp [untilChecked,stop,safe,st,hit],kept.trans (carries_sound copy)⟩
def ldr9 (buf addr : Nat) (s : State) : Option State := do
  guard (byteLoad addr s && checked buf 2 s)
  guard ((s.code s.pc.toNat >>= decode) == some (.ldrPart 0 9 10 0))
  let t ← step s
  guard (received addr s t)
  return t

theorem ldr9_sound {buf addr : Nat} {s t : State} {v : BitVec 8}
    (ok : ldr9 buf addr s = some t) (h : s.mem addr = some v) :
    step s = some t ∧ byteLoad addr s = true ∧
    (s.code s.pc.toNat >>= decode) = some (.ldrPart 0 9 10 0) ∧
    t.regs 9 = v.zeroExtend 64 ∧ ∀ i < 2, t.mem (buf+i) = s.mem (buf+i) := by
  simp [ldr9,guard,Option.bind_eq_some_iff] at ok
  obtain ⟨⟨hit,safe⟩,⟨word,code,dec⟩,st,recv⟩ := ok
  have scanOk : scan buf 2 1 s = some t := by simp [scan,safe,st]
  exact ⟨st,hit,by simp [code,dec],by simpa [received,code,dec,h] using recv,
    (scan_sound _ _ _ _ _ scanOk).2⟩

theorem ldr_stop {buf addr : Nat} {s t : State} (ok : ldr9 buf addr s = some t) :
    byteLoad addr s = true ∧ step s = some t ∧ received addr s t = true ∧ checked buf 2 s = true := by
  simp [ldr9,guard,Option.bind_eq_some_iff] at ok
  exact ⟨ok.1.1,ok.2.2.1,ok.2.2.2,ok.1.2⟩

theorem scheduled_one {buf addr : Nat} {s p t : State}
    (hit : untilChecked buf (byteLoad addr) 1024 s = some p)
    (ok : ldr9 buf addr p = some t) : one buf addr s = some t := by
  obtain ⟨_,st,recv,safe⟩ := ldr_stop ok
  simp [one,guard,hit,st,recv,safe]

def readAdd (s : State) (w : Word) : Option State := do
  guard (atReadRequest s)
  let buf := (s.regs 1).toNat
  let e ← untilChecked buf (atEOF buf) 1024 (pair s w)
  let c ← untilChecked buf atClose 1024 (reply e 0)
  let p ← untilChecked buf (byteLoad buf) 1024 (reply c 0)
  let a ← ldr9 buf buf p
  let b ← between buf 1024 false a
  let u ← ldr9 buf (buf+1) b
  toSum u

theorem loaded9 {buf addr : Nat} {s p q : State} {v : BitVec 8}
    (path : ∃ k < 1024, run k s = some p)
    (preserve : ∀ i < 2, p.mem (buf+i) = s.mem (buf+i))
    (hit : ldr9 buf addr p = some q) (value : p.mem addr = some v) :
    LoadedByte buf addr s q v ∧ q.regs 9 = v.zeroExtend 64 ∧
      ∀ i < 2, q.mem (buf+i) = p.mem (buf+i) := by
  obtain ⟨st,load,decodeOK,dst,keep⟩ := ldr9_sound hit value
  simp [byteLoad,decodeOK] at load
  refine ⟨⟨p,0,9,10,0,path,st,decodeOK,rfl,by decide,?_,value,dst,?_⟩,dst,keep⟩
  · simpa using load.2
  · exact fun i h => ⟨preserve i h,(keep i h).trans (preserve i h)⟩

/-- The first load writes X9. The second writes X9 again, with the
    first byte now in X20. The same post-load state feeds the ADD. -/
theorem read_add_sound {s t : State} {w : Word} (ok : readAdd s w = some t) :
    let buf := (s.regs 1).toNat
    atReadRequest s = true ∧
    ReadReturn privateCell 4096 107 s (pair s w) cell
      (.ok 2 [[w.extractLsb' 0 8,w.extractLsb' 8 8]]) ∧
    (∃ e c p a b u x,
      (∃ k < 1024, run k (pair s w) = some e) ∧ atEOF buf e = true ∧
      (∃ k < 1024, run k (reply e 0) = some c) ∧ atClose c = true ∧
      (∃ k < 1024, run k (reply c 0) = some p) ∧
      ldr9 buf buf p = some a ∧ (∃ k < 1024, run k a = some b) ∧
      ldr9 buf (buf+1) b = some u ∧ consume buf (pair s w) = some u ∧ run 16 u = some x ∧
      (x.code x.pc.toNat >>= decode) = some (.addReg 0 20 21 0) ∧
      step x = some t ∧ Darwin.InlineAdd.toSum u = some t ∧
      LoadedByte buf buf (reply c 0) a (w.extractLsb' 0 8) ∧
      LoadedByte buf (buf+1) a u (w.extractLsb' 8 8) ∧
      a.regs 9 = (w.extractLsb' 0 8).zeroExtend 64 ∧ u.regs 20 = a.regs 9 ∧
      u.regs 9 = (w.extractLsb' 8 8).zeroExtend 64) ∧
    (t.regs 0).toNat = sumOf w := by
  simp [readAdd,guard,Option.bind_eq_some_iff] at ok
  obtain ⟨ready,e,he,c,hc,p,hp,a,ha,b,hb,u,hu,add⟩ := ok
  have rd := ready
  simp [atReadRequest] at rd
  have post := pair_return s w rd.1.2 (read_ready s rd.1.2 rd.2)
  obtain ⟨_,_,_,bs,eq,_,bytes⟩ := read_success post.toCallContract
  simp at eq
  subst bs
  obtain ⟨se,ee,me⟩ := until_sound _ _ _ _ _ he
  obtain ⟨sc,ec,mc⟩ := until_sound _ _ _ _ _ hc
  obtain ⟨sp,_,mp⟩ := until_sound _ _ _ _ _ hp
  have kept (i : Nat) (h : i < 2) : p.mem ((s.regs 1).toNat+i) =
      (pair s w).mem ((s.regs 1).toNat+i) :=
    (mp i h).trans ((mc i h).trans (me i h))
  obtain ⟨first,lo,ma⟩ := loaded9 sp mp ha
    ((kept 0 (by decide)).trans (bytes 0 (by simp)))
  obtain ⟨stopOK,saved⟩ := between_sound hb
  have cons : consume (s.regs 1).toNat (pair s w) = some u := by
    simp [consume,he,hc,scheduled_one hp ha,scheduled_one stopOK hu]
  obtain ⟨steps,_,mb⟩ := until_sound _ _ _ _ _ stopOK
  have atHi := (mb 1 (by decide)).trans ((ma 1 (by decide)).trans (kept 1 (by decide)))
  obtain ⟨second,hi,_⟩ := loaded9 steps mb hu (atHi.trans (bytes 1 (by simp)))
  have low : u.regs 20 = (w.extractLsb' 0 8).zeroExtend 64 := by
    have op := hu
    simp [ldr9,guard,Option.bind_eq_some_iff] at op
    obtain ⟨_,⟨word,code,dec⟩,st,_⟩ := op
    have eq := Option.some.inj (st.symm.trans (step_of_decode code dec (by rfl)))
    subst u
    exact saved.trans lo
  obtain ⟨x,rx,opcode,st,ans,_⟩ := Darwin.InlineAdd.toSum_sound (w:=w) add low hi
  exact ⟨ready,post,⟨e,c,p,a,b,u,x,se,ee,sc,ec,sp,ha,steps,hu,cons,rx,opcode,st,add,first,second,lo,low.trans lo.symm,hi⟩,ans⟩
end Darwin.InlineAdd
