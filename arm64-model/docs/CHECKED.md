# What each form was checked against

Source: `rems-project/sail-arm`, `arm-v9.4-a/src/instrs64.sail` and `v8_base.sail` (BSD-3-Clause-Clear, derived by Arm's
tool from Arm's own ASL for the Armv9-A specification; the README of that repository says so). Looked at on 24 December 2026,
read from the file itself; nothing of this project was sent anywhere. Sail is Arm's text, with the system
registers and the memory system, the model here has neither.

**Encodings.** For every form there is at least one 32-bit word in `test/A64Test`: the newer forms have words that LLVM's
assembler wrote (the `emitted` and `floats` tables, which Lean checks with `encode` and `decode`), the older ones have
anchors and decode tests written by hand. A script took every `__DecodeA64_*` clause of `instrs64.sail` (1,014 clauses with a bit pattern of 32 places) and named, for each word, the
clauses whose fixed bits it matches. Every word matches a clause of the instruction it is meant to be (column 2: the name of
the `decode_*` function of Sail that it reached). Bits that the Sail pattern leaves free and this model fixes (`sf` = 1,
the width of a load, the precision of a float) were read one by one against the `decode_*` function.
That is a check of the words in the tests, not of every word that `decode` accepts: the comparison with a processor, which
makes its own words, covers the rest, and an exhaustive comparison of `decode` with the Sail patterns is not done.

**Semantics.** `read`: the `execute_*` function of Sail (and the helper it calls, as named) was read against the Lean
`exec` case. Where it says otherwise, the Lean case was not read against Sail line by line.

| Form | Encoding word, and the Sail decode clause it reached | Sail `execute_aarch64_instrs_*` | Semantics |
|---|---|---|---|
| `addImm` | `91000420` (decode test) = /add_addsub_imm/integer_arithmetic_add_sub_immediate; 4 word(s) | integer_arithmetic_add_sub_immediate | read |
| `subImm` | `d1000420` (decode test) = /sub_addsub_imm/integer_arithmetic_add_sub_immediate; 6 word(s) | integer_arithmetic_add_sub_immediate | read |
| `addReg` | `8b020020` (decode test) = /add_addsub_shift/integer_arithmetic_add_sub_shiftedreg; 2 word(s) | integer_arithmetic_add_sub_shiftedreg | read |
| `subReg` | `cb020020` (sub x0, x1, x2) = sub_addsub_shift/integer_arithmetic_add_sub_shiftedreg; anchor word | integer_arithmetic_add_sub_shiftedreg | read |
| `movZ` | `d2800020` (decode test) = /movz/integer_ins_ext_insert_movewide; 2 word(s) | integer_ins_ext_insert_movewide | read |
| `movK` | `f2a00020` (decode test) = /movk/integer_ins_ext_insert_movewide; 2 word(s) | integer_ins_ext_insert_movewide | read |
| `ldr` | `f9400020` (decode test) = /ldr_imm_gen/memory_single_general_immediate_unsigned; 2 word(s) | memory_single_general_immediate_unsigned / _signed_offset_normal | read |
| `str` | `f9000020` (decode test) = /str_imm_gen/memory_single_general_immediate_unsigned; 4 word(s) | memory_single_general_immediate_unsigned / _signed_offset_normal | read |
| `b` | `14000000` (decode test) = /b_uncond/branch_unconditional_immediate; 2 word(s) | branch_unconditional_immediate | read |
| `bl` | `94000000` (decode test) = /bl/branch_unconditional_immediate; 2 word(s) | branch_unconditional_immediate | read |
| `ret` | `d65f03c0` (decode test) = /ret/branch_unconditional_register; 2 word(s) | branch_unconditional_register | read |
| `addsImm` | `b1000420` (decode test) = /adds_addsub_imm/integer_arithmetic_add_sub_immediate; 4 word(s) | integer_arithmetic_add_sub_immediate | read |
| `subsImm` | `f1000420` (decode test) = /subs_addsub_imm/integer_arithmetic_add_sub_immediate; 6 word(s) | integer_arithmetic_add_sub_immediate | read |
| `addsReg` | `ab020020` (decode test) = /adds_addsub_shift/integer_arithmetic_add_sub_shiftedreg; 2 word(s) | integer_arithmetic_add_sub_shiftedreg | read |
| `subsReg` | `eb020020` (decode test) = /subs_addsub_shift/integer_arithmetic_add_sub_shiftedreg; 4 word(s) | integer_arithmetic_add_sub_shiftedreg | read |
| `andReg` | `8a020020` (decode test) = /and_log_shift/integer_logical_shiftedreg; 2 word(s) | integer_logical_shiftedreg | read |
| `orrReg` | `aa020020` (decode test) = /orr_log_shift/integer_logical_shiftedreg; 6 word(s) | integer_logical_shiftedreg | read |
| `eorReg` | `ca020020` (decode test) = /eor_log_shift/integer_logical_shiftedreg; 2 word(s) | integer_logical_shiftedreg | read |
| `andsReg` | `ea020020` (decode test) = /ands_log_shift/integer_logical_shiftedreg; 4 word(s) | integer_logical_shiftedreg | read |
| `bCond` | `54000000` (decode test) = /b_cond/branch_conditional_cond; 6 word(s) | branch_conditional_cond | read |
| `cbz` | `b4000000` (decode test) = /cbz/branch_conditional_compare; 4 word(s) | branch_conditional_compare | read |
| `cbnz` | `b5000000` (decode test) = /cbnz/branch_conditional_compare; 2 word(s) | branch_conditional_compare | read |
| `addExt` | `8b220020` (decode test) = /add_addsub_ext/integer_arithmetic_add_sub_extendedreg; 6 word(s) | integer_arithmetic_add_sub_extendedreg + ExtendReg | read |
| `subExt` | `cb22c020` (sub x0, x1, w2, sxtw) = sub_addsub_ext/integer_arithmetic_add_sub_extendedreg; anchor word | integer_arithmetic_add_sub_extendedreg + ExtendReg | read |
| `addsExt` | `ab224020` (adds x0, x1, w2, uxtw) = adds_addsub_ext/integer_arithmetic_add_sub_extendedreg; anchor word | integer_arithmetic_add_sub_extendedreg + ExtendReg | read |
| `subsExt` | `eb228820` (decode test) = /subs_addsub_ext/integer_arithmetic_add_sub_extendedreg; 4 word(s) | integer_arithmetic_add_sub_extendedreg + ExtendReg | read |
| `tbz` | `36000000` (decode test) = /tbz/branch_conditional_test; 4 word(s) | branch_conditional_test | read |
| `tbnz` | `37ffffe3` (decode test) = /tbnz/branch_conditional_test; 4 word(s) | branch_conditional_test | read |
| `andImm` | `92401c20` (decode test) = /and_log_imm/integer_logical_immediate; 2 word(s) | integer_logical_immediate | read |
| `orrImm` | `b200f3e0` (decode test) = /orr_log_imm/integer_logical_immediate; 4 word(s) | integer_logical_immediate | read |
| `eorImm` | `d2410020` (anchor `eorTopAnchor`) = eor_log_imm/integer_logical_immediate | integer_logical_immediate | read |
| `andsImm` | `f2607c3f` (decode test) = /ands_log_imm/integer_logical_immediate; 2 word(s) | integer_logical_immediate | read |
| `stp` | `a9bf7bfd` (decode test) = /stp_gen/memory_pair_general_pre_idx; 2 word(s) | memory_pair_general_* (old forms; compared with the oracle) | encoding read; semantics by the oracle only |
| `ldp` | `a8c17bfd` (decode test) = /ldp_gen/memory_pair_general_post_idx; 6 word(s) | memory_pair_general_* (old forms; compared with the oracle) | encoding read; semantics by the oracle only |
| `movN` | `92c24683` (movn x3, #4660, lsl #32) = /movn/integer_ins_ext_insert_movewide; 1 word(s) | integer_ins_ext_insert_movewide | read |
| `addImmHigh` | `9140043f` (add sp, x1, #1, lsl #12) = /add_addsub_imm/integer_arithmetic_add_sub_immediate; 1 word(s) | integer_arithmetic_add_sub_immediate | read |
| `subImmHigh` | `d17fffe0` (sub x0, sp, #4095, lsl #12) = /sub_addsub_imm/integer_arithmetic_add_sub_immediate; 1 word(s) | integer_arithmetic_add_sub_immediate | read |
| `adr` | `30ffffe5` (adr x5, . - 3) = /adr/integer_arithmetic_address_pc_rel; 1 word(s) | integer_arithmetic_address_pc_rel | read |
| `adc` | `9a030041` (adc x1, x2, x3) = /adc/integer_arithmetic_add_sub_carry; 1 word(s) | integer_arithmetic_add_sub_carry | read |
| `adcs` | `ba030041` (adcs x1, x2, x3) = /adcs/integer_arithmetic_add_sub_carry; 1 word(s) | integer_arithmetic_add_sub_carry | read |
| `sbc` | `da030041` (sbc x1, x2, x3) = /sbc/integer_arithmetic_add_sub_carry; 1 word(s) | integer_arithmetic_add_sub_carry | read |
| `sbcs` | `fa030041` (sbcs x1, x2, x3) = /sbcs/integer_arithmetic_add_sub_carry; 1 word(s) | integer_arithmetic_add_sub_carry | read |
| `ornReg` | `aa2803e7` (mvn x7, x8) = /orn_log_shift/integer_logical_shiftedreg; 2 word(s) | integer_logical_shiftedreg | read |
| `lslv` | `9ac32041` (lsl x1, x2, x3) = /lslv/integer_shift_variable; 1 word(s) | integer_shift_variable | read |
| `lsrv` | `9ac32441` (lsr x1, x2, x3) = /lsrv/integer_shift_variable; 1 word(s) | integer_shift_variable | read |
| `asrv` | `9ac32841` (asr x1, x2, x3) = /asrv/integer_shift_variable; 1 word(s) | integer_shift_variable | read |
| `rorv` | `9ac32c41` (ror x1, x2, x3) = /rorv/integer_shift_variable; 1 word(s) | integer_shift_variable | read |
| `rorvW` | `1ac32c41` (ror w1, w2, w3) = /rorv/integer_shift_variable; 1 word(s) | integer_shift_variable | read |
| `ubfm` | `d3401c41` (ubfx x1, x2, #0, #8) = /ubfm/integer_bitfield; 2 word(s) | integer_bitfield (wmask/tmask) | read |
| `sbfm` | `93407c41` (sxtw x1, w2) = /sbfm/integer_bitfield; 2 word(s) | integer_bitfield (wmask/tmask) | read |
| `madd` | `9b037c41` (mul x1, x2, x3) = /madd/integer_arithmetic_mul_uniform_add_sub; 1 word(s) | integer_arithmetic_mul_uniform_add_sub | read |
| `msub` | `9b039041` (msub x1, x2, x3, x4) = /msub/integer_arithmetic_mul_uniform_add_sub; 1 word(s) | integer_arithmetic_mul_uniform_add_sub | read |
| `umulh` | `9bc37c41` (umulh x1, x2, x3) = /umulh/integer_arithmetic_mul_widening_64_128hi; 1 word(s) | integer_arithmetic_mul_widening_64_128hi | read |
| `smulh` | `9b437c41` (smulh x1, x2, x3) = /smulh/integer_arithmetic_mul_widening_64_128hi; 1 word(s) | integer_arithmetic_mul_widening_64_128hi | read |
| `udiv` | `9ac30841` (udiv x1, x2, x3) = /udiv/integer_arithmetic_div; 1 word(s) | integer_arithmetic_div | read |
| `sdiv` | `9ac30c41` (sdiv x1, x2, x3) = /sdiv/integer_arithmetic_div; 1 word(s) | integer_arithmetic_div | read |
| `clz` | `dac01041` (clz x1, x2) = /clz_int/integer_arithmetic_cnt; 1 word(s) | integer_arithmetic_cnt | read |
| `rbit` | `dac00041` (rbit x1, x2) = /rbit_int/integer_arithmetic_rbit; 1 word(s) | integer_arithmetic_rbit | read |
| `rev` | `dac00c41` (rev x1, x2) = /rev/integer_arithmetic_rev; 1 word(s) | integer_arithmetic_rev (container size 64/32/16) | read |
| `revW` | `5ac00841` (rev w1, w2) = /rev/integer_arithmetic_rev; 1 word(s) | integer_arithmetic_rev (container size 64/32/16) | read |
| `rev16W` | `5ac00441` (rev16 w1, w2) = /rev16_int/integer_arithmetic_rev; 1 word(s) | integer_arithmetic_rev (container size 64/32/16) | read |
| `csel` | `9a83b041` (csel x1, x2, x3, lt) = /csel/integer_conditional_select; 1 word(s) | integer_conditional_select | read |
| `csinc` | `9a9f17e1` (cset x1, eq) = /csinc/integer_conditional_select; 1 word(s) | integer_conditional_select | read |
| `ldrPart` | `397ffc41` (ldrb w1, [x2, #4095]) = /ldrb_imm/memory_single_general_immediate_unsigned; 3 word(s) | memory_single_general_immediate_unsigned / _signed_offset_normal | read |
| `strPart` | `3900005f` (strb wzr, [x2]) = /strb_imm/memory_single_general_immediate_unsigned; 3 word(s) | memory_single_general_immediate_unsigned / _signed_offset_normal | read |
| `ldur` | `f8500041` (ldur x1, [x2, #-256]) = /ldur_gen/memory_single_general_immediate_signed_offset_normal; 2 word(s) | memory_single_general_immediate_unsigned / _signed_offset_normal | read |
| `stur` | `f80ff041` (stur x1, [x2, #255]) = /stur_gen/memory_single_general_immediate_signed_offset_normal; 2 word(s) | memory_single_general_immediate_unsigned / _signed_offset_normal | read |
| `ldar` | `c8dffc41` (ldar x1, [x2]) = /ldar/memory_ordered; 2 word(s) | memory_ordered | read |
| `stlr` | `889ffc41` (stlr w1, [x2]) = /stlr/memory_ordered; 1 word(s) | memory_ordered | read |
| `swpal` | `f8e18062` (swpal x1, x2, [x3]) = /swp/memory_atomicops_swp; 1 word(s) | memory_atomicops_swp + MemAtomic | read |
| `ldaddal` | `38e103e2` (ldaddalb w1, w2, [sp]) = /ldaddb/memory_atomicops_ld; 1 word(s) | memory_atomicops_ld + MemAtomic | read |
| `ldclral` | `78e11062` (ldclralh w1, w2, [x3]) = /ldclrh/memory_atomicops_ld; 1 word(s) | memory_atomicops_ld + MemAtomic | read |
| `ldeoral` | `b8e12062` (ldeoral w1, w2, [x3]) = /ldeor/memory_atomicops_ld; 1 word(s) | memory_atomicops_ld + MemAtomic | read |
| `ldsetal` | `f8e13062` (ldsetal x1, x2, [x3]) = /ldset/memory_atomicops_ld; 1 word(s) | memory_atomicops_ld + MemAtomic | read |
| `ldsmaxal` | `f8e14062` (ldsmaxal x1, x2, [x3]) = /ldsmax/memory_atomicops_ld; 1 word(s) | memory_atomicops_ld + MemAtomic | read |
| `ldsminal` | `38e15062` (ldsminalb w1, w2, [x3]) = /ldsminb/memory_atomicops_ld; 1 word(s) | memory_atomicops_ld + MemAtomic | read |
| `ldumaxal` | `b8e16062` (ldumaxal w1, w2, [x3]) = /ldumax/memory_atomicops_ld; 1 word(s) | memory_atomicops_ld + MemAtomic | read |
| `lduminal` | `78e17062` (lduminalh w1, w2, [x3]) = /lduminh/memory_atomicops_ld; 1 word(s) | memory_atomicops_ld + MemAtomic | read |
| `casal` | `c8e1fc62` (casal x1, x2, [x3]) = /cas/memory_atomicops_cas_single; 2 word(s) | memory_atomicops_cas_single + MemAtomic | read |
| `br` | `d61f0200` (br x16) = /br/branch_unconditional_register; 1 word(s) | branch_unconditional_register | read |
| `blr` | `d63f0120` (blr x9) = /blr/branch_unconditional_register; 1 word(s) | branch_unconditional_register | read |
| `nop` | `d503201f` (nop) = /hint/system_hints; 1 word(s) | system_hints / system_barriers_dmb (no state) | read |
| `yield` | `d503203f` (yield) = /hint/system_hints; 1 word(s) | system_hints / system_barriers_dmb (no state) | read |
| `dmbIsh` | `d5033bbf` (dmb ish) = /dmb/system_barriers_dmb; 1 word(s) | system_hints / system_barriers_dmb (no state) | read |
| `fadd` | `1e232841` (fadd s1, s2, s3) = /fadd_float/float_arithmetic_add_sub; 1 word(s) | float_arithmetic_add_sub (FPAdd/FPSub, FPProcessNaNs) | NaN order read; rounding by recorded cases only |
| `fsub` | `1e7d3bdf` (fsub d31, d30, d29) = /fsub_float/float_arithmetic_add_sub; 1 word(s) | float_arithmetic_add_sub (FPAdd/FPSub, FPProcessNaNs) | NaN order read; rounding by recorded cases only |
| `fmul` | `1e630841` (fmul d1, d2, d3) = /fmul_float/float_arithmetic_mul_product; 1 word(s) | float_arithmetic_mul_product / _div | not read line by line; recorded cases only |
| `fdiv` | `1e3f1841` (fdiv s1, s2, s31) = /fdiv_float/float_arithmetic_div; 1 word(s) | float_arithmetic_mul_product / _div | not read line by line; recorded cases only |
| `fmax` | `1e634841` (fmax d1, d2, d3) = /fmax_float/float_arithmetic_max_min; 1 word(s) | float_arithmetic_max_min + FPMax__1 + FPMaxNum | read |
| `fmin` | `1e235841` (fmin s1, s2, s3) = /fmin_float/float_arithmetic_max_min; 1 word(s) | float_arithmetic_max_min + FPMax__1 + FPMaxNum | read |
| `fmaxnm` | `1e236841` (fmaxnm s1, s2, s3) = /fmaxnm_float/float_arithmetic_max_min; 1 word(s) | float_arithmetic_max_min + FPMax__1 + FPMaxNum | read |
| `fminnm` | `1e637841` (fminnm d1, d2, d3) = /fminnm_float/float_arithmetic_max_min; 1 word(s) | float_arithmetic_max_min + FPMax__1 + FPMaxNum | read |
| `fmadd` | `1f431041` (fmadd d1, d2, d3, d4) = /fmadd_float/float_arithmetic_mul_add_sub; 2 word(s) | float_arithmetic_mul_add_sub (FPMulAdd) | operand order and negation read; NaN rule by recorded cases |
| `fabs` | `1e60c041` (fabs d1, d2) = /fabs_float/float_arithmetic_unary; 1 word(s) | float_arithmetic_unary | read (FPSqrt not line by line) |
| `fneg` | `1e214041` (fneg s1, s2) = /fneg_float/float_arithmetic_unary; 1 word(s) | float_arithmetic_unary | read (FPSqrt not line by line) |
| `fsqrt` | `1e61c041` (fsqrt d1, d2) = /fsqrt_float/float_arithmetic_unary; 1 word(s) | float_arithmetic_unary | read (FPSqrt not line by line) |
| `frintn` | `1e244041` (frintn s1, s2) = /frintn_float/float_arithmetic_round_frint; 1 word(s) | float_arithmetic_round_frint + FPRoundInt | read |
| `frintp` | `1e64c041` (frintp d1, d2) = /frintp_float/float_arithmetic_round_frint; 1 word(s) | float_arithmetic_round_frint + FPRoundInt | read |
| `frintm` | `1e254041` (frintm s1, s2) = /frintm_float/float_arithmetic_round_frint; 1 word(s) | float_arithmetic_round_frint + FPRoundInt | read |
| `frintz` | `1e65c041` (frintz d1, d2) = /frintz_float/float_arithmetic_round_frint; 1 word(s) | float_arithmetic_round_frint + FPRoundInt | read |
| `frinta` | `1e264041` (frinta s1, s2) = /frinta_float/float_arithmetic_round_frint; 1 word(s) | float_arithmetic_round_frint + FPRoundInt | read |
| `fcmp` | `1e622020` (fcmp d1, d2) = /fcmp_float/float_compare_uncond; 2 word(s) | float_compare_uncond + FPCompare | read |
| `fcvt` | `1e22c041` (fcvt d1, s2) = /fcvt_float/float_convert_fp; 2 word(s) | float_convert_fp (FPConvert) | NaN rule not read; recorded cases |
| `fmovTo` | `9e670041` (fmov d1, x2) = /fmov_float_gen/float_convert_int; 2 word(s) | float_convert_int (FPConvOp_MOV_*) | read |
| `fmovFrom` | `9e660041` (fmov x1, d2) = /fmov_float_gen/float_convert_int; 2 word(s) | float_convert_int (FPConvOp_MOV_*) | read |
| `fcvtzs` | `9e780041` (fcvtzs x1, d2) = /fcvtzs_float_int/float_convert_int; 2 word(s) | float_convert_int + FPToFixed | read |
| `fcvtzu` | `9e390041` (fcvtzu x1, s2) = /fcvtzu_float_int/float_convert_int; 2 word(s) | float_convert_int + FPToFixed | read |
| `scvtf` | `1e620041` (scvtf d1, w2) = /scvtf_float_int/float_convert_int; 2 word(s) | float_convert_int + FixedToFP | not read line by line; recorded cases |
| `ucvtf` | `9e630041` (ucvtf d1, x2) = /ucvtf_float_int/float_convert_int; 2 word(s) | float_convert_int + FixedToFP | not read line by line; recorded cases |
| `cnt` | `0e205841` (cnt v1.8b, v2.8b) = /cnt_advsimd/vector_arithmetic_unary_cnt; 1 word(s) | vector_arithmetic_unary_cnt | read |
| `addv` | `0e31b841` (addv b1, v2.8b) = /addv_advsimd/vector_reduce_add_simd; 1 word(s) | vector_reduce_add_simd | read |
| `umov` | `0e013c41` (umov w1, v2.b[0]) = /umov_advsimd/vector_transfer_integer_move_unsigned; 1 word(s) | vector_transfer_integer_move_unsigned | read |

## What the reading found

No wrong rule. Things that Sail does and this model leaves out, on purpose and written in the README: the alignment
fault of an atomic, `LDAR`/`STLR` and the exclusive forms; the acquire/release orderings (one thread); `FPCR` other than 0 (flush to zero, default NaN, rounding mode, `AH`/`NEP`
variants, which Sail tests with `HaveAltFP`/`IsMerging`) and `FPSR`; MTE and pointer-authentication checks (`BR`/`RET`
without `PAC`); guarded-page `BTYPE`; GCS (guarded control stack) records for `BL`/`RET`, which a process on a chip with GCS
turned on would meet. Each of these is a place where the model says more than the chip promises for some setting
of the system; the proofs must say that the program does not set them.

Not done: a line-by-line reading of `FPRound`, `FPMulAdd`, `FPSqrt`, `FPConvert`, `FixedToFP` and the pair
instructions' `execute` against `Float.lean` and `Exec.lean`; for those the evidence is the recorded cases. An exhaustive
comparison of the decoders (`decode` against all Sail patterns for all words) would be the next check.
