// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

// The DLL of the red-zone check: `trace` sets the trap flag, calls `callback(argument)`, clears it, and returns what the callback returned.
// The vectored handler runs on the stepped thread's stack, below the interrupted `rsp`, as every Windows exception handler does.
use core::arch::asm;
use core::ffi::c_void;
use core::sync::atomic::{AtomicU64, Ordering::Relaxed};
static STEPS: AtomicU64 = AtomicU64::new(0);
static CLOBBER: AtomicU64 = AtomicU64::new(0);
static LOWEST: AtomicU64 = AtomicU64::new(u64::MAX);
#[repr(C)] struct Record { code: u32, flags: u32, next: *mut c_void, addr: *mut c_void, n: u32, info: [usize; 15] }
#[repr(C)] struct Pointers { record: *mut Record, context: *mut u8 }
extern "system" { fn AddVectoredExceptionHandler(first: u32, h: unsafe extern "system" fn(*mut Pointers) -> i32) -> *mut c_void; }
const EFLAGS: usize = 0x44; // CONTEXT.EFlags
unsafe extern "system" fn handler(p: *mut Pointers) -> i32 {
    if (*(*p).record).code == 0x8000_0004 {
        STEPS.fetch_add(1, Relaxed);
        let rsp = *((*p).context.add(0x98) as *const u64);
        let probe = 0u8; // where the handler's own frame is, relative to the interrupted rsp
        let _ = probe; LOWEST.fetch_min(rsp.wrapping_sub(((*p).context as u64).min((*p).record as u64)), Relaxed);
        if CLOBBER.load(Relaxed) != 0 { core::ptr::write_bytes((rsp - 128) as *mut u8, 0xA5, 128); }
        *((*p).context.add(EFLAGS) as *mut u32) |= 0x100; // keep stepping
        return -1; // EXCEPTION_CONTINUE_EXECUTION
    }
    0
}
#[no_mangle] pub unsafe extern "system" fn trace(callback: unsafe extern "system" fn(u64) -> u64, argument: u64) -> u64 {
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| { AddVectoredExceptionHandler(1, handler); });
    let result: u64;
    asm!("pushfq", "or qword ptr [rsp], 0x100", "popfq", "nop", // the trap flag takes effect after the next instruction
         "sub rsp, 32", "call {f}", "add rsp, 32",
         "pushfq", "and qword ptr [rsp], ~0x100", "popfq",
         f = in(reg) callback, in("rcx") argument, lateout("rax") result, clobber_abi("system"));
    result
}
#[no_mangle] pub extern "system" fn steps() -> u64 { STEPS.load(Relaxed) }

#[no_mangle] pub extern "system" fn set_clobber(on: u64) { CLOBBER.store(on, Relaxed); }
#[no_mangle] pub extern "system" fn gap() -> u64 { LOWEST.load(Relaxed) }

// The planted faults: code that keeps a value below `rsp` for an instruction, as the generators did before. The check has to catch them.
core::arch::global_asm!(
    ".globl rattle_leaky",
    "rattle_leaky:",
    "mov qword ptr [rsp - 8], rcx",
    "nop",
    "mov rax, qword ptr [rsp - 8]",
    "ret",
    // leaky_spin(n): n times store a word below rsp and read it back; returns how many times it was not the same.
    ".globl rattle_leaky_spin",
    "rattle_leaky_spin:",
    "mov r10, rcx",
    "xor eax, eax",
    "mov r8, 0x1234567",
    "2:",
    "mov qword ptr [rsp - 8], r8",
    "mov r9, qword ptr [rsp - 8]",
    "cmp r9, r8",
    "je 3f",
    "inc rax",
    "3:",
    "dec r10",
    "jnz 2b",
    "ret",
);
extern "system" {
    fn rattle_leaky(x: u64) -> u64;
}
#[no_mangle] pub unsafe extern "system" fn trace_leaky(x: u64) -> u64 { trace(rattle_leaky, x) }
extern "system" {
    fn rattle_leaky_spin(n: u64) -> u64;
}
#[no_mangle] pub unsafe extern "system" fn leaky_spin(n: u64) -> u64 { rattle_leaky_spin(n) }
