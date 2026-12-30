-- SPDX-License-Identifier: Apache-2.0
import Darwin.FixtureCalls
open A64 Darwin.Stream Darwin.StartupSearch Darwin.Selected Darwin.Call
namespace Darwin.TinyReturn

/-! One small Darwin executable. The first two host calls use scripted
replies. At the arithmetic block we check the words and the frame,
then derive the argument to exit without testing the answer. -/

def tailWords : List (BitVec 32) :=
  [0xd3401c00,0x910003bf,0xa8c17bfd,0xd65f03c0]

def block : List (BitVec 32) := 0xd2800040 :: 0xd2800021 :: 0x8b010000 :: tailWords

theorem finish (s : State) (h : loaded s.code s.pc tailWords)
    (aligned : (s.regs 29).toNat % 16 = 0) (sum : s.regs 0 = 3) :
    ∃ t, run 4 s = some t ∧ t.pc = readMem s (s.regs 29 + 8) ∧
      t.regs 0 = 3 ∧ t.sp = s.regs 29 + 16 ∧ t.regs 27 = s.regs 27 ∧
      t.mem = s.mem ∧ t.code = s.code := by
  simp only [tailWords,loaded] at h
  obtain ⟨hd,he,hf,hg,_⟩ := h
  have dd : decode 0xd3401c00#32 = some (.ubfm 0 0 0 7) := by decide
  have de : decode 0x910003bf#32 = some (.addImm 31 29 0) := by decide
  have df : decode 0xa8c17bfd#32 = some (.ldp 29 30 31 1 2) := by decide
  have dg : decode 0xd65f03c0#32 = some (.ret 30) := by decide
  let d := exec s (.ubfm 0 0 0 7)
  let e := exec d (.addImm 31 29 0)
  let f := exec e (.ldp 29 30 31 1 2)
  have sp : e.sp = s.regs 29 := by
    change s.regs 29 + 0 = _
    simp
  have safe : spFault e (.ldp 29 30 31 1 2) = false := by
    simp [spFault,baseOf,sp,aligned]
  rw [run_of_decode 3 hd dd rfl, run_of_decode (s := d) 2 he de rfl,
    run_of_decode (s := e) 1 hf df safe, run_of_decode (s := f) 0 hg dg rfl]
  refine ⟨exec f (.ret 30),rfl,?_,?_,?_,rfl,rfl,rfl⟩
  · change readMem e (e.sp + 8) = _
    rw [sp]
    rfl
  · change bitfield false (s.regs 0) 0 7 = 3
    rw [sum,Darwin.Exit.low_byte]
    decide
  · change e.sp + 16 = _
    rw [sp]

/-- Two immediate loads, ADD, byte mask and frame return. -/
theorem returns (s : State) (h : loaded s.code s.pc block)
    (aligned : (s.regs 29).toNat % 16 = 0) :
    ∃ t, run 7 s = some t ∧ t.pc = readMem s (s.regs 29 + 8) ∧
      t.regs 0 = 3 ∧ t.sp = s.regs 29 + 16 ∧ t.regs 27 = s.regs 27 ∧
      t.mem = s.mem ∧ t.code = s.code := by
  unfold block at h
  obtain ⟨ha,hb,hc,rest⟩ := h
  have da : decode 0xd2800040#32 = some (.movZ 0 2 0) := by decide
  have db : decode 0xd2800021#32 = some (.movZ 1 1 0) := by decide
  have dc : decode 0x8b010000#32 = some (.addReg 0 0 1 0) := by decide
  let a := exec s (.movZ 0 2 0)
  let b := exec a (.movZ 1 1 0)
  let c := exec b (.addReg 0 0 1 0)
  have sum : c.regs 0 = 3 := by
    change b.regs 0 + (b.regs 1 <<< 0) = 3
    rw [show b.regs 0 = 2 from rfl,show b.regs 1 = 1 from rfl]
    decide
  rw [run_of_decode 6 ha da rfl, run_of_decode (s := a) 5 hb db rfl,
    run_of_decode (s := b) 4 hc dc rfl]
  exact finish c rest aligned sum

open Darwin.FixtureImports Darwin.Selected.Commands Darwin.EntryLayout

/-- The small image has a 64 KiB text segment. Restrict all modeled fetches,
    including those after a host reply, to the corresponding code window. -/
def initial (b : ByteArray) : State :=
  { start b with code := fun a =>
      if a + 4 ≤ base + 0x10000 then (start b).code a else none }

def shape (b : ByteArray) : Bool :=
  decide (offset b = 0xc038 ∧ field b 12 4 = 2 ∧ field b 16 4 = positions.length ∧
    field b 20 4 = 0x2f8 ∧ field b 0x80 8 = base ∧ field b 0x88 8 = 0x10000 ∧
    field b 0x90 8 = 0 ∧ field b 0x98 8 = 0x10000 ∧ field b 0xa4 4 = 5 ∧
    dataOff b = 0x10000 ∧ field b 0x118 8 = base + 0x10000 ∧
    field b 0x168 8 = base + 0x10000 ∧ field b 0x178 4 = 0x10000 ∧
    fix b = 0x18000 ∧ stop b ≤ b.size) &&
  follows b 0x318 32 positions && segmentsFit b && noUnixThread b &&
  positions.map (fun p => field b p 4) ==
    [25,25,25,25,0x80000034,0x80000033,2,11,14,27,50,0x80000028,12,29] &&
  decide (field b 0x2d8 4 = 24 ∧ field b 0x1ec 4 = 1728) &&
  mainCommands b == [0x2b8] && textCommands b == [0x68] &&
  matchesBytes b 0x2e8 "/usr/lib/libSystem.B.dylib" &&
  chainOK b && binds b 0 exitTarget "_exit" &&
  binds b 6 0x8010000000000006 "_mmap" && binds b 94 0x801000000000005e "_signal"

open Darwin.Write Darwin.Exit Darwin.FixtureCalls

def slot : Reloc := ⟨0xd2800010,0xf2a00030,0,1,0x10000,by decide,by decide,by decide⟩

def acceptsTail (b : ByteArray) (s : State) : Bool :=
  ((List.range 8).all fun i => s.mem (base + 0x10000 + i) == (init b).mem (base + 0x10000 + i)) &&
  prefixMatches s.code s.pc block &&
  prefixMatches s.code (readMem s (s.regs 29 + 8)) (callWords slot) &&
  decide (s.pc = 0x10000c01c ∧ readMem s (s.regs 29 + 8) = 0x10000c268 ∧
    s.regs 27 = 0x100000000 ∧ (s.regs 29).toNat % 16 = 0 ∧ readMem s (s.regs 27 + slot.offset) = exitTarget)

theorem toExit {b : ByteArray} (s : State) (pass : acceptsTail b s = true) :
    ∃ t, run 12 s = some t ∧ t.pc = exitTarget ∧ t.regs 0 = 3 ∧
      ∀ status, service ((t.regs 0).extractLsb' 0 32) (.normal status) → status = 3 := by
  simp only [acceptsTail,Bool.and_eq_true,decide_eq_true_eq] at pass
  obtain ⟨⟨⟨_,words⟩,stub⟩,_,_,_,align,bind⟩ := pass
  obtain ⟨u,ret,pc,value,_,baseReg,mem,code⟩ := returns s (matches_loaded _ _ _ words) align
  have tail : loaded u.code u.pc (callWords slot) := by
    rw [code,pc]
    exact matches_loaded _ _ _ stub
  have dest := call_pc (p := slot) u
  rw [baseReg] at dest
  have target : (called slot u).pc = exitTarget := by
    rw [dest]
    simpa only [readMem,readByte,mem] using bind
  refine ⟨called slot u,run_join ret (execute_call u tail),target,value,?_⟩
  intro status
  change service ((u.regs 0).extractLsb' 0 32) (.normal status) → _
  rw [value]
  exact fun h => h

def reachBody (b : ByteArray) : Option State := do
  guard (header b && checkPrefix b && shape b)
  let m ← via b 6 0x8010000000000006 71 (initial b)
  guard (accepts m (.mapping 44 0x220000000))
  let sig ← via b 94 0x801000000000005e 70 (reply m 0x220000000)
  guard (accepts sig .signal)
  let s ← run 14 (reply sig 0)
  guard (acceptsTail b s)
  return s

/-- From the selected entry to the modeled exit call. The last implication
    assumes normal completion, leaving interruption and divergence open. -/
theorem linked {b : ByteArray} {s : State} (pass : reachBody b = some s) :
    header b = true ∧ checkPrefix b = true ∧ shape b = true ∧
    ∃ m sig t, Via b 6 0x8010000000000006 71 (initial b) m ∧ accepts m (.mapping 44 0x220000000) = true ∧
      Via b 94 0x801000000000005e 70 (reply m 0x220000000) sig ∧ accepts sig .signal = true ∧
      run 14 (reply sig 0) = some s ∧ run 12 s = some t ∧ t.pc = exitTarget ∧
      t.regs 0 = 3 ∧ ∀ status, service ((t.regs 0).extractLsb' 0 32) (.normal status) → status = 3 := by
  simp [reachBody,guard,Option.bind_eq_some_iff] at pass
  obtain ⟨⟨hd,pre,layout⟩,m,r1,a1,sig,r2,a2,r3,ok⟩ := pass
  obtain ⟨t,result⟩ := toExit s ok
  exact ⟨hd,pre,layout,m,sig,t,via_sound r1,a1,via_sound r2,a2,r3,result⟩

end Darwin.TinyReturn
