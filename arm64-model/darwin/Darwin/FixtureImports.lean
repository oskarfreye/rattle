-- SPDX-License-Identifier: Apache-2.0
import Darwin.Commands
import Darwin.InlineRead

open A64 Darwin.Stream Darwin.EntryLayout Darwin.Selected.Commands
namespace Darwin.FixtureImports

/-! Check the file-sum fixtures before the synthetic host interprets a raw
chained pointer as a call target. This checks selected file fields and the
initial memory of this model. It does not simulate dyld or prove which
slot the calling instruction used. -/
def dataOff (b : ByteArray) := field b 0x128 8
def fix (b : ByteArray) := field b 0x1e8 4
def imports (b : ByteArray) := fix b + 76
def names (b : ByteArray) := fix b + 524
def stop (b : ByteArray) := fix b + 1728

def matchesBytes (b : ByteArray) (atPos : Nat) (name : String) : Bool :=
  (name.toUTF8.data.toList ++ [0]).zipIdx.all fun (byte,i) => b[atPos+i]? == some byte

-- Use the command walk from Commands, with this fixture's complete list
-- of command types. The only library command is LC_LOAD_DYLIB at 0x2d0.
def headerOK (b : ByteArray) : Bool :=
  decide (field b 0 4 = 0xfeedfacf ∧ field b 4 4 = 0x100000c ∧ field b 12 4 = 2 ∧
    field b 16 4 = positions.length ∧ field b 20 4 = 0x2f8 ∧
    (dataOff b = 0x2c000 ∨ dataOff b = 0x30000) ∧ dataOff b + 0x8000 = fix b ∧
    stop b ≤ b.size) &&
  follows b 0x318 32 positions &&
  positions.map (fun p => field b p 4) ==
    [25,25,25,25,0x80000034,0x80000033,2,11,14,27,50,0x80000028,12,29]

def segmentsOK (b : ByteArray) : Bool :=
  matchesBytes b 0x108 "__DATA" && matchesBytes b 0x148 "__got" &&
  matchesBytes b 0x158 "__DATA" && matchesBytes b 0x1a0 "__LINKEDIT" &&
  matchesBytes b 0x2e8 "/usr/lib/libSystem.B.dylib" &&
  decide (field b 0x88 8 = dataOff b ∧ field b 0x98 8 = dataOff b ∧
    field b 0x118 8 = base + dataOff b ∧ field b 0x120 8 = 0x30000 ∧
    field b 0x130 8 = 0x8000 ∧ field b 0x140 4 = 1 ∧
    field b 0x168 8 = base + dataOff b ∧ field b 0x170 8 = 896 ∧
    field b 0x178 4 = dataOff b ∧ field b 0x188 4 = 6 ∧
    field b 0x1c0 8 = fix b ∧ 1728 ≤ field b 0x1c8 8 ∧
    fix b + field b 0x1c8 8 ≤ b.size ∧ field b 0x1ec 4 = 1728 ∧ field b 0x2d8 4 = 24)

-- Fixups header, segment starts, then one 16 KiB page with pointer
-- format 6. The first chain starts at the beginning of __DATA.
def chainOK (b : ByteArray) : Bool :=
  let f := fix b
  [0,32,76,524,112,1,0].zipIdx.all (fun (x,i) => field b (f+4*i) 4 == x) &&
  [4,0,0,20,0,24].zipIdx.all (fun (x,i) => field b (f+32+4*i) 4 == x) &&
  decide (field b (f+56) 2 = 16384 ∧ field b (f+58) 2 = 6 ∧ field b (f+60) 8 = dataOff b ∧
    field b (f+68) 4 = 0 ∧ field b (f+72) 2 = 1 ∧ field b (f+74) 2 = 0)

-- Each slot binds its own ordinal, with next = 2 in four-byte units
-- except at the last slot, where the chain ends.
def raw (i : Nat) := (if i = 111 then 0x8000000000000000 else 0x8010000000000000) + i
def slotWord (b : ByteArray) (i : Nat) := field b (dataOff b + 8*i) 8
-- A four-byte import has an eight-bit library ordinal, one weak bit
-- and a 23-bit offset into the symbol strings.
def entryWord (b : ByteArray) (i : Nat) := field b (imports b + 4*i) 4
def targetName (b : ByteArray) (i : Nat) := names b + entryWord b i / 512

def address (b : ByteArray) (i : Nat) := base + dataOff b + 8*i

def binds (b : ByteArray) (i : Nat) (pc : Word) (sym : String) : Bool :=
  decide (i < 112 ∧ slotWord b i = pc.toNat ∧ entryWord b i % 512 = 1 ∧
    targetName b i + sym.toUTF8.size < stop b) &&
  matchesBytes b (targetName b i) sym && present (init b) (address b i) 8 &&
    load (init b) 3 (BitVec.ofNat 64 (address b i)) == pc

def expected : List (Nat × Word × String) :=
  [(0,exitTarget,"_exit"),(1,0x8010000000000001,"___error"),
   (2,readTarget,Rows.read.symbol),(3,writeTarget,Rows.write.symbol),
   (4,0x8010000000000004,"_openat"),(5,closeTarget,"_close"),
   (6,0x8010000000000006,"_mmap"),(11,0x801000000000000b,"_fstat"),
   (94,0x801000000000005e,"_signal")]

def validateImports (b : ByteArray) : Bool :=
  headerOK b && segmentsOK b && chainOK b &&
    (List.range 112).all (fun i => slotWord b i == raw i) &&
    expected.all fun (i,pc,sym) => binds b i pc sym

def Bound (b : ByteArray) (i : Nat) (pc : Word) (sym : String) : Prop :=
  i < 112 ∧ address b i + 8 ≤ 2^64 ∧
  slotWord b i = raw i ∧ slotWord b i = pc.toNat ∧
  entryWord b i % 512 = 1 ∧ targetName b i + sym.toUTF8.size < stop b ∧ stop b ≤ b.size ∧
  (∀ byte j, (byte,j) ∈ (sym.toUTF8.data.toList ++ [0]).zipIdx →
    b[targetName b i+j]? = some byte) ∧
  (∀ j < 8, ((init b).mem (address b i+j)).isSome) ∧
  load (init b) 3 (BitVec.ofNat 64 (address b i)) = pc

theorem bound {b : ByteArray} {i : Nat} {pc : Word} {sym : String}
    (ok : validateImports b = true) (want : (i,pc,sym) ∈ expected) :
    Bound b i pc sym := by
  simp only [validateImports,Bool.and_eq_true] at ok
  have hit := List.all_eq_true.mp ok.2 (i,pc,sym) want
  change binds b i pc sym = true at hit
  simp only [binds,Bool.and_eq_true,decide_eq_true_eq,beq_iff_eq] at hit
  obtain ⟨⟨⟨⟨lt,addr,ord,term⟩,name⟩,mem⟩,loadOK⟩ := hit
  have h := ok.1.1.1.1
  simp only [headerOK,Bool.and_eq_true,decide_eq_true_eq] at h
  obtain ⟨⟨⟨_,_,_,_,_,fits,_,size⟩,_⟩,_⟩ := h
  have slot := List.all_eq_true.mp ok.1.2 i (List.mem_range.mpr lt)
  refine ⟨lt,?_,eq_of_beq slot,addr,ord,term,size,?_,present_at mem,loadOK⟩
  · unfold address base
    omega
  · intro byte j hj
    exact eq_of_beq (List.all_eq_true.mp name (byte,j) hj)

open Darwin.InlineRead Darwin.Selected Darwin.PairSum Darwin.Write

def checked (b : ByteArray) (w : Word) : Option State := do
  guard (validateImports b)
  let s ← bootSelected b
  sumRequest s w

theorem checked_sound {b : ByteArray} {w : Word} {out : State}
    (ok : checked b w = some out) :
    Walk b 0x318 32 positions.length positions ∧ segmentsOK b = true ∧ chainOK b = true ∧
    (∀ i pc sym, (i,pc,sym) ∈ expected → Bound b i pc sym) ∧
    Bound b 2 readTarget Rows.read.symbol ∧ Bound b 3 writeTarget Rows.write.symbol ∧
    Bound b 5 closeTarget "_close" ∧
    ∃ s, bootSelected b = some s ∧ sumRequest s w = some out ∧
      callAt s readTarget = true ∧ callAt out writeTarget = true ∧
      request out (lineBytes (sumOf w)) := by
  simp [checked,guard,Option.bind_eq_some_iff] at ok
  obtain ⟨valid,s,start,done⟩ := ok
  have allOk := valid
  simp only [validateImports,Bool.and_eq_true] at allOk
  have head := allOk.1.1.1.1
  simp only [headerOK,Bool.and_eq_true] at head
  obtain ⟨⟨_,walk⟩,_⟩ := head
  obtain ⟨ready,_,⟨_,_,_,write⟩,line⟩ := sum_request_sound done
  simp only [atReadRequest,Bool.and_eq_true] at ready
  exact ⟨follows_sound walk,allOk.1.1.1.2,allOk.1.1.2,fun _ _ _ => bound valid,
    bound valid (by decide),bound valid (by decide),bound valid (by decide),
    s,start,done,ready.1.1.1,write,line⟩

end Darwin.FixtureImports
