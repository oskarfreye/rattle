-- SPDX-License-Identifier: Apache-2.0
import Darwin.Selected

namespace Darwin.Selected.Commands
open A64 Darwin.EntryLayout Darwin.Stream Darwin.StartupSearch
open Darwin.PositiveWrites Darwin.ReadSearch Darwin.WriteSearch Darwin.Call Darwin.PairSum Darwin.Write

/-- Command boundaries for these two example images. -/
def positions : List Nat :=
  [32,0x68,0x100,0x198,0x1e0,0x1f0,0x200,0x218,0x268,0x288,0x2a0,0x2b8,0x2d0,0x308]

/-- Follow exactly n aligned command sizes from p to stop. -/
inductive Walk (b : ByteArray) (stop : Nat) : Nat → Nat → List Nat → Prop where
  | done : Walk b stop stop 0 []
  | step {p n ps} :
      8 ≤ field b (p+4) 4 → field b (p+4) 4 % 8 = 0 →
      p + field b (p+4) 4 ≤ stop →
      Walk b stop (p + field b (p+4) 4) n ps →
      Walk b stop p (n+1) (p::ps)

def follows (b : ByteArray) (stop p : Nat) : List Nat → Bool
  | [] => p == stop
  | q::qs =>
    let size := field b (p+4) 4
    decide (p = q ∧ 8 ≤ size ∧ size % 8 = 0 ∧ p+size ≤ stop) &&
      follows b stop (p+size) qs

theorem follows_sound {b : ByteArray} {stop p : Nat} {ps : List Nat}
    (ok : follows b stop p ps = true) : Walk b stop p ps.length ps := by
  induction ps generalizing p with
  | nil =>
    simp [follows] at ok
    subst p
    exact .done
  | cons q qs ih =>
    simp only [follows, Bool.and_eq_true, decide_eq_true_eq] at ok
    obtain ⟨⟨rfl,h,a,z⟩,next⟩ := ok
    exact .step h a z (ih next)

/-- Bound every segment header before inspecting its name. -/
def segmentsFit (b : ByteArray) := positions.all fun p =>
  field b p 4 != 25 || decide (72 ≤ field b (p+4) 4)

def mainCommands (b : ByteArray) := positions.filter fun p => field b p 4 == 0x80000028
/-- Six name bytes and NUL. A nonzero suffix after NUL cannot hide a second match. -/
def textCommands (b : ByteArray) := positions.filter fun p =>
  field b p 4 == 25 && field b (p+8) 7 == 0x545845545f5f

def noUnixThread (b : ByteArray) := positions.all fun p => field b p 4 != 5

def validate (b : ByteArray) : Bool :=
  let stop := 32 + field b 20 4
  decide (stop ≤ b.size ∧ stop ≤ 0xc000 ∧ field b 16 4 = positions.length ∧ field b 12 4 = 2) &&
  follows b stop 32 positions && segmentsFit b && noUnixThread b &&
  decide (mainCommands b = [0x2b8] ∧ textCommands b = [0x68] ∧
    field b 0x70 16 = 0x545845545f5f ∧ field b 0x6c 4 = 152 ∧ field b 0xa8 4 = 1 ∧
    field b 0x80 8 = base ∧ field b 0x88 8 = 0x2c000 ∧
    field b 0x90 8 = 0 ∧ field b 0x98 8 = 0x2c000 ∧
    field b 0xa4 4 = 5 ∧ 0x2c000 ≤ b.size)

def Layout (b : ByteArray) : Prop :=
    32 + field b 20 4 ≤ b.size ∧ 32 + field b 20 4 ≤ 0xc000 ∧
    32 + field b 20 4 ≤ offset b ∧ noUnixThread b = true ∧
    (∀ p ∈ positions, field b p 4 = 25 → 72 ≤ field b (p+4) 4) ∧
    Walk b (32 + field b 20 4) 32 (field b 16 4) positions ∧
    field b 12 4 = 2 ∧ mainCommands b = [0x2b8] ∧ textCommands b = [0x68] ∧
    field b 0x2bc 4 = 24 ∧ field b 0x70 16 = 0x545845545f5f ∧ field b 0x6c 4 = 152 ∧ field b 0xa8 4 = 1 ∧
    field b 0x80 8 = base ∧ field b 0x88 8 = 0x2c000 ∧ field b 0x98 8 = 0x2c000 ∧
    field b 0x90 8 = 0 ∧ field b 0xa4 4 = 5 ∧
    offset b + 24 ≤ field b 0x98 8 ∧ field b 0x98 8 ≤ b.size ∧
    (start b).pc = BitVec.ofNat 64 (field b 0x80 8 + (offset b - field b 0x90 8))

theorem sound {b : ByteArray} (pass : validate b = true) (hdr : header b = true) :
    Layout b := by
  simp only [validate, Bool.and_eq_true, decide_eq_true_eq] at pass
  obtain ⟨⟨⟨⟨⟨size,limit,count,kind⟩,walk⟩,segments⟩,thread⟩,entry,text,name,seg,sect,vm,span,file,len,rx,fits⟩ := pass
  simp only [header, decide_eq_true_eq] at hdr
  have fit : ∀ p ∈ positions, field b p 4 = 25 → 72 ≤ field b (p+4) 4 := by
    intro p mem isSeg
    have ok := List.all_eq_true.mp segments p mem
    simpa [isSeg] using ok
  refine ⟨size, limit, Nat.le_trans limit hdr.2.2.2.2.1, thread, fit,
    count.symm ▸ follows_sound walk, kind, entry, text, hdr.2.2.2.1, name,
    seg, sect, vm, span, len, file, rx, ?_, ?_, ?_⟩
  · rw [len]
    exact hdr.2.2.2.2.2.2.1
  · rw [len]
    exact fits
  · rw [vm,file,Nat.sub_zero]
    rfl

/-- This fixed layout is checked on the same bytes as the two execution replays. -/
def verify (value : Word → Nat) (b : ByteArray) (w : Word) :=
  validate b && combinedValue value b w

def checked (b : ByteArray) (w : Word) := verify sumOf b w

theorem verify_sound {value : Word → Nat} {b : ByteArray} {w : Word} (pass : verify value b w = true)
    (plan : List Nat) (sum : plan.sum = (lineBytes (value w)).length)
    (pos : ∀ n ∈ plan, 0 < n) :
    Layout b ∧ header b = true ∧ selectedLayout b = true ∧
      ∃ t, TraceValue value ExactRequests ReadMoves 7136 (viaMain b) (start b) (delta b) w plan t := by
  obtain ⟨valid,run⟩ := Bool.and_eq_true_iff.mp pass
  have trace := combined_value_sound run plan sum pos
  exact ⟨sound valid trace.1, trace⟩

theorem checked_sound {b : ByteArray} {w : Word} (pass : checked b w = true)
    (plan : List Nat) (sum : plan.sum = (lineBytes (sumOf w)).length)
    (pos : ∀ n ∈ plan, 0 < n) :
    Layout b ∧ header b = true ∧ selectedLayout b = true ∧
      ∃ t, TraceFrom ExactRequests ReadMoves 7136 (viaMain b) (start b) (delta b) w plan t :=
  verify_sound (value := sumOf) pass plan sum pos

/-- Two successful specifications must agree at this input. -/
theorem one_result {b : ByteArray} {w : Word} {f g : Word → Nat}
    (hf : verify f b w = true) (hg : verify g b w = true) : f w = g w := by
  have e := (Bool.and_eq_true_iff.mp (Bool.and_eq_true_iff.mp hf).2).2
  have h := (Bool.and_eq_true_iff.mp (Bool.and_eq_true_iff.mp hg).2).2
  unfold checkValue at e h
  cases hb : bootSelected b <;> simp only [hb] at e h
  case none => contradiction
  case some s =>
    cases hr : readToWrite s w <;> simp only [hr] at e h
    case none => contradiction
    case some t =>
      have a := (Bool.and_eq_true_iff.mp e).1
      have z := (Bool.and_eq_true_iff.mp h).1
      exact unique_sum (line_bound a) (line_bound z) (line_sound a) (line_sound z)

end Darwin.Selected.Commands
