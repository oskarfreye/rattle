-- SPDX-License-Identifier: Apache-2.0
import Darwin.Commands
namespace Darwin.Selected.Placement
open A64 Darwin.Stream Darwin.Selected Darwin.EntryLayout Darwin.Selected.Commands

theorem fetch_bounds {b : ByteArray} (ok : Layout b) (a : Nat) :
    ((start b).code a).isSome = true ↔
      field b 0x80 8 + 0xc000 ≤ a ∧
      a + 4 ≤ field b 0x80 8 + field b 0x98 8 := by
  obtain ⟨_,_,_,_,_,_,_,_,_,_,_,_,_,addr,_,size,_,_,_,fits,_⟩ := ok
  rw [addr, size]
  rw [size] at fits
  change (if base+0xc000 ≤ a ∧ a+4 ≤ base+0x2c000 ∧ a+4 ≤ base+b.size then
      some (BitVec.ofNat 32 ((List.range 4).foldr
        (fun i v => 256*v + b[a-base+i]!.toNat) 0))
    else none).isSome = true ↔ _
  split
  · simp only [Option.isSome_some, true_iff]
    omega
  · simp only [Option.isSome_none, Bool.false_eq_true, false_iff]
    omega

theorem prefix_in_code {b : ByteArray} (ok : Layout b) (hdr : header b = true)
    (i : Nat) (h : i < 6) :
    ((start b).code (base + offset b + 4*i)).isSome = true := by
  rw [fetch_bounds ok]
  obtain ⟨_,_,_,_,_,_,_,_,_,_,_,_,_,addr,_,_,_,_,room,_,_⟩ := ok
  rw [addr]
  simp only [header,decide_eq_true_eq] at hdr
  omega

private theorem fold_bytes (b : ByteArray) (k : Nat) (ok : k + 4 ≤ b.size) :
    ((List.range 4).foldr (fun i v => 256*v + b[k+i]!.toNat) 0) =
      Darwin.EntryLayout.field b k 4 := by
    unfold Darwin.EntryLayout.field
    have aux (xs : List Nat) (small : ∀ i ∈ xs, i < 4) :
        xs.foldr (fun i v => 256*v + b[k+i]!.toNat) 0 =
        xs.foldr (fun i v => (b[k+i]?.getD 0).toNat + 256*v) 0 := by
      induction xs with
      | nil => rfl
      | cons i xs ih =>
        have range := small i (by simp)
        have fits : k + i < b.size := by omega
        simp only [List.foldr_cons, ih (fun j hj => small j (by simp [hj])),
          getElem?_pos b (k+i) fits, getElem!_pos b (k+i) fits, Option.getD_some]
        exact Nat.add_comm _ _
    exact aux _ (fun _ mem => List.mem_range.mp mem)

theorem fetch_at {b : ByteArray} {a : Nat} (hit : ((start b).code a).isSome = true) :
    a - base + 4 ≤ b.size ∧
    (start b).code a = some (BitVec.ofNat 32 (field b (a-base) 4)) := by
  simp only [start, init, writeMem] at hit ⊢
  split at hit
  · rename_i h
    rw [if_pos h]
    refine ⟨by omega, ?_⟩
    rw [fold_bytes b (a-base) (by omega)]
  · contradiction

theorem entry_bytes {b : ByteArray} (ok : Layout b) (hdr : header b = true)
    (i : Nat) (h : i < 6) :
    offset b + 4*i + 4 ≤ b.size ∧
    (start b).code (base + offset b + 4*i) =
      some (BitVec.ofNat 32 (field b (offset b + 4*i) 4)) := by
  have f := fetch_at (prefix_in_code ok hdr i h)
  rw [show base + offset b + 4*i - base = offset b + 4*i by omega] at f
  exact f

/-- Transfer instruction presence across two nonwrapping address windows.
This says nothing about the behavior of PC-relative instructions. -/
theorem move_loaded {src dst : Nat → Option (BitVec 32)} {p q : Nat}
    {ws : List (BitVec 32)}
    (old : loaded src (BitVec.ofNat 64 p) ws)
    (before : p + 4 * ws.length ≤ 2^64)
    (after : q + 4 * ws.length ≤ 2^64)
    (same : ∀ i, i < ws.length → dst (q+4*i) = src (p+4*i)) :
    loaded dst (BitVec.ofNat 64 q) ws := by
  induction ws generalizing p q with
  | nil => exact True.intro
  | cons x xs ih =>
    simp only [List.length_cons] at before after same
    obtain ⟨first,rest⟩ := old
    constructor
    · rw [BitVec.toNat_ofNat, Nat.mod_eq_of_lt (by omega : q < 2^64)]
      rw [BitVec.toNat_ofNat, Nat.mod_eq_of_lt (by omega : p < 2^64)] at first
      have eq := same 0 (by omega)
      simp only [Nat.mul_zero, Nat.add_zero] at eq
      exact eq.trans first
    · rw [show (4 : Word) = BitVec.ofNat 64 4 by rfl, ← BitVec.ofNat_add] at rest ⊢
      apply ih rest (by omega) (by omega)
      intro i hi
      have h := same (i+1) (by omega)
      rwa [show q+4*(i+1) = q+4+4*i by omega, show p+4*(i+1) = p+4+4*i by omega] at h

/-- Check only the layout and the startup prefix. No host calls or input word. -/
def accepts (b : ByteArray) := validate b && header b && checkPrefix b

theorem placed_entry {b : ByteArray}
    (hit : accepts b = true) (s : State) (image : Nat)
    (fits : image + offset b + 24 ≤ 2^64)
    (pc : s.pc = BitVec.ofNat 64 (image + offset b))
    (reads : ∀ i, i < 6 → s.code (image + offset b + 4*i) =
      some (BitVec.ofNat 32 (field b (offset b + 4*i) 4))) :
    Darwin.Startup.Result s (BitVec.ofNat 64 (offset b)) := by
  simp only [accepts, Bool.and_eq_true] at hit
  obtain ⟨⟨valid,hdr⟩,pre⟩ := hit
  have bytes := entry_bytes (Commands.sound valid hdr) hdr
  simp only [header, decide_eq_true_eq] at hdr
  simp only [checkPrefix, Bool.and_eq_true, decide_eq_true_eq] at pre
  obtain ⟨loadedAt, lo, hi, imm⟩ := pre
  have source := matches_loaded _ _ _ loadedAt
  rw [show (start b).pc = BitVec.ofNat 64 (base + offset b) by rfl] at source
  refine Darwin.Startup.startup_prefix _ _ _ _ _ _ ?_ lo hi imm
  rw [pc]
  apply move_loaded source _ fits
  · intro i h
    exact (reads i h).trans (bytes i h).2.symm
  · simp only [Darwin.Startup.words,List.length_cons,List.length_nil,base]
    omega

/-- For this particular prefix, X27 recovers the chosen image address.
Only the six code reads and entry PC are assumed of the incoming state.
Require room for the next PC as well as the six words. -/
theorem placed_registers {b : ByteArray}
    (hit : accepts b = true) (s : State) (image : Nat)
    (fits : image + offset b + 24 < 2^64)
    (pc : s.pc = BitVec.ofNat 64 (image + offset b))
    (reads : ∀ i, i < 6 → s.code (image + offset b + 4*i) =
      some (BitVec.ofNat 32 (field b (offset b + 4*i) 4))) :
    ∃ t, run 6 s = some t ∧ (t.regs 27).toNat = image ∧
      t.pc.toNat = image + offset b + 24 ∧ t.regs 19 = s.regs 1 ∧
      t.regs 20 = s.regs 2 ∧ t.regs 18 = s.regs 18 ∧
      t.sp = s.sp ∧ t.mem = s.mem ∧ t.code = s.code := by
  obtain ⟨t, steps, x27, x19, x20, x18, sp, mem, code, next⟩ :=
    placed_entry hit s image (Nat.le_of_lt fits) pc reads
  refine ⟨t,steps,?_,?_,x19,x20,x18,sp,mem,code⟩
  · rw [x27, pc, BitVec.ofNat_add, BitVec.add_sub_cancel, BitVec.toNat_ofNat]
    exact Nat.mod_eq_of_lt (by omega)
  · rw [next, pc, show (24 : Word) = BitVec.ofNat 64 24 by rfl,
      ← BitVec.ofNat_add, BitVec.toNat_ofNat, Nat.mod_eq_of_lt fits]

end Darwin.Selected.Placement
