-- Copyright 2026 Open Rattle contributors
-- SPDX-License-Identifier: Apache-2.0

import A64
import A64Test.Execute
import A64Test.SP

namespace A64Test

/-! A load or store whose base is SP stops when SP is not a multiple of 16: `step` is `none`.
The processor takes an SP alignment fault (Arm ARM, `CheckSPAlignment`; Linux sets
`SCTLR_EL1.SA0`), and the model has no faults. The check looks at SP before the instruction,
also for pre- and post-index. Other instructions, and a base that is not SP, are not asked. -/

open A64

/-- `step` of one word at pc 0 with SP = `sp`. -/
def stepAt0 (sp : Nat) (i : Instr) : Option State :=
  step (spSt sp |> withCode 0 (encode i))

def stops (sp : Nat) (i : Instr) : Bool := (stepAt0 sp i).isNone
def runs (sp : Nat) (i : Instr) : Bool := (stepAt0 sp i).isSome

-- Every form with a base: SP = 0x1008 stops it, SP = 0x1010 does not.
theorem ldrStops : stops 0x1008 (.ldr 0 31 0) = true := by decide
theorem ldrRuns : runs 0x1010 (.ldr 0 31 0) = true := by decide
theorem strStops : stops 0x1008 (.str 1 31 1) = true := by decide
theorem strRuns : runs 0x1010 (.str 1 31 1) = true := by decide
theorem ldrPartStops : stops 0x1004 (.ldrPart 0 1 31 0) = true := by decide
theorem ldrPartRuns : runs 0x1010 (.ldrPart 0 1 31 0) = true := by decide
theorem strPartStops : stops 0x1001 (.strPart 2 1 31 0) = true := by decide
theorem strPartRuns : runs 0x1010 (.strPart 2 1 31 0) = true := by decide
theorem ldurStops : stops 0x1008 (.ldur 3 1 31 8) = true := by decide
theorem ldurRuns : runs 0x1010 (.ldur 3 1 31 8) = true := by decide
theorem sturStops : stops 0x1008 (.stur 3 1 31 8) = true := by decide
theorem sturRuns : runs 0x1010 (.stur 3 1 31 8) = true := by decide
theorem ldarStops : stops 0x1008 (.ldar 3 1 31) = true := by decide
theorem ldarRuns : runs 0x1010 (.ldar 3 1 31) = true := by decide
theorem stlrStops : stops 0x1008 (.stlr 3 1 31) = true := by decide
theorem stlrRuns : runs 0x1010 (.stlr 3 1 31) = true := by decide
theorem swpalStops : stops 0x1008 (.swpal 3 2 1 31) = true := by decide
theorem swpalRuns : runs 0x1010 (.swpal 3 2 1 31) = true := by decide
theorem ldaddalStops : stops 0x1008 (.ldaddal 3 2 1 31) = true := by decide
theorem ldclralStops : stops 0x1008 (.ldclral 3 2 1 31) = true := by decide
theorem ldeoralStops : stops 0x1008 (.ldeoral 3 2 1 31) = true := by decide
theorem ldsetalStops : stops 0x1008 (.ldsetal 3 2 1 31) = true := by decide
theorem ldsmaxalStops : stops 0x1008 (.ldsmaxal 3 2 1 31) = true := by decide
theorem ldsminalStops : stops 0x1008 (.ldsminal 3 2 1 31) = true := by decide
theorem ldumaxalStops : stops 0x1008 (.ldumaxal 3 2 1 31) = true := by decide
theorem lduminalStops : stops 0x1008 (.lduminal 3 2 1 31) = true := by decide
theorem casalStops : stops 0x1008 (.casal 3 2 1 31) = true := by decide
theorem casalRuns : runs 0x1010 (.casal 3 2 1 31) = true := by decide
-- pre-index, post-index and signed offset of the pairs: the SP before the step counts
theorem stpPreStops : stops 0x1008 (.stp 29 30 31 3 0x7F) = true := by decide  -- stp x29, x30, [sp, #-8]!
theorem stpPreRuns : runs 0x1010 (.stp 29 30 31 3 0x7E) = true := by decide     -- stp x29, x30, [sp, #-16]!
theorem stpPostStops : stops 0x1008 (.stp 29 30 31 1 2) = true := by decide
theorem stpOffStops : stops 0x1008 (.stp 29 30 31 2 2) = true := by decide
theorem ldpPostStops : stops 0x1008 (.ldp 29 30 31 1 2) = true := by decide
theorem ldpOffStops : stops 0x1008 (.ldp 29 30 31 2 2) = true := by decide
theorem ldpPreStops : stops 0x1008 (.ldp 29 30 31 3 2) = true := by decide
theorem ldpPostRuns : runs 0x1010 (.ldp 29 30 31 1 2) = true := by decide
-- an SP that is aligned before and not after still runs the instruction: the next one stops
theorem preIndexChecksBefore : runs 0x1010 (.stp 29 30 31 3 0x7F) = true := by decide  -- #-8 from 0x1010

-- what the check does not touch: a base that is not SP, however unaligned the address is
theorem baseNotSp : runs 0x1008 (.ldr 0 1 0) = true := by decide
theorem unalignedAddressIsFine : runs 0x1010 (.ldrPart 2 0 1 0) = true := by decide
-- and an SP that is not aligned does nothing to the instructions that are not loads or stores
theorem addSpRuns : runs 0x1008 (.addImm 31 31 16) = true := by decide
theorem movFromSpRuns : runs 0x1008 (.addImm 1 31 0) = true := by decide
theorem cmpSpRuns : runs 0x1008 (.subsImm 31 31 8) = true := by decide
theorem retRuns : runs 0x1008 (.ret 30) = true := by decide

-- the frame of `SP.lean` with an SP that is off by 8: its first store stops it
theorem stackFrameMisaligned : (step (spSt 0x1008 |> withReg 1 0xABCD |> withCode 0 (encode (.subImm 31 31 16))
    |> withCode 4 (encode (.str 1 31 0)))).isSome = true := by decide

end A64Test
