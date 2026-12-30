// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

// inject.rs MODE SECONDS EXE [ARGS]: runs EXE and, from 1.5 s on, hits each of its threads for SECONDS: MODE apc = special user APCs
// (QueueUserAPC2), MODE suspend = suspend, overwrite the 128 bytes below rsp, resume. Prints `ok` if EXE ends with 0, `wrong` if it ends with 1
// (it found a wrong result), `crashed` for any other end.
use std::os::windows::io::AsRawHandle;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};
type H = *mut core::ffi::c_void;
#[repr(C)] #[derive(Default, Clone, Copy)] struct Te { size: u32, usage: u32, tid: u32, owner: u32, base: i32, delta: i32, flags: u32 }
#[repr(C, align(16))] struct Ctx { b: [u8; 1232] }
extern "system" {
    fn CreateToolhelp32Snapshot(f: u32, p: u32) -> H;
    fn Thread32First(s: H, e: *mut Te) -> i32;
    fn Thread32Next(s: H, e: *mut Te) -> i32;
    fn OpenThread(a: u32, i: i32, t: u32) -> H;
    fn CloseHandle(h: H) -> i32;
    fn GetModuleHandleA(n: *const u8) -> H;
    fn GetProcAddress(m: H, n: *const u8) -> usize;
    fn QueueUserAPC2(f: usize, t: H, d: usize, fl: u32) -> i32;
    fn SuspendThread(t: H) -> u32;
    fn ResumeThread(t: H) -> u32;
    fn GetThreadContext(t: H, c: *mut Ctx) -> i32;
    fn WriteProcessMemory(p: H, a: usize, b: *const u8, n: usize, w: *mut usize) -> i32;
    fn GetProcessId(h: H) -> u32;
}
fn threads(pid: u32) -> Vec<u32> {
    let mut out = vec![];
    unsafe {
        let s = CreateToolhelp32Snapshot(4, 0);
        let mut e = Te { size: core::mem::size_of::<Te>() as u32, ..Default::default() };
        let mut ok = Thread32First(s, &mut e);
        while ok != 0 { if e.owner == pid { out.push(e.tid); } ok = Thread32Next(s, &mut e); }
        CloseHandle(s);
    }
    out
}
fn main() {
    let a: Vec<String> = std::env::args().collect();
    let (mode, secs, exe) = (a[1].as_str(), a[2].parse::<u64>().unwrap(), &a[3]);
    let mut child = Command::new(exe).args(&a[4..]).stdout(Stdio::piped()).spawn().unwrap();
    let proc_h = child.as_raw_handle() as H;
    let pid = unsafe { GetProcessId(proc_h) };
    std::thread::sleep(Duration::from_millis(1500));
    let hs: Vec<H> = threads(pid).into_iter().map(|t| unsafe { OpenThread(0x1F03FF, 0, t) }).filter(|h| !h.is_null()).collect();
    let routine = unsafe { GetProcAddress(GetModuleHandleA(b"kernel32.dll\0".as_ptr()), (if mode=="apcexit" {&b"ExitProcess\0"[..]} else {&b"SwitchToThread\0"[..]}).as_ptr()) };
    let (mut hits, mut fails) = (0u64, 0u64);
    let t0 = Instant::now();
    let junk = [0xA5u8; 128];
    'o: while t0.elapsed() < Duration::from_secs(secs) {
        for &h in &hs {
            if let Ok(Some(_)) = child.try_wait() { break 'o; }
            unsafe {
                if mode == "apc" || mode == "apcexit" {
                    if QueueUserAPC2(routine, h, 77, 1) != 0 { hits += 1 } else { fails += 1 }
                } else {
                    if SuspendThread(h) == u32::MAX { fails += 1; continue; }
                    let mut c = Ctx { b: [0; 1232] };
                    c.b[0x30..0x34].copy_from_slice(&0x100001u32.to_le_bytes());
                    if GetThreadContext(h, &mut c) != 0 {
                        let rsp = u64::from_le_bytes(c.b[0x98..0xA0].try_into().unwrap()) as usize;
                        let mut w = 0usize;
                        if WriteProcessMemory(proc_h, rsp - 128, junk.as_ptr(), 128, &mut w) != 0 { hits += 1 } else { fails += 1 }
                    } else { fails += 1 }
                    ResumeThread(h);
                }
            }
        }
        if mode == "apc" || mode == "apcexit" { std::thread::sleep(Duration::from_micros(200)); }
    }
    let out = child.wait_with_output().unwrap();
    let code = out.status.code().unwrap_or(-1);
    println!("{}", if code == 0 { "ok" } else if code == 1 { "wrong" } else { "crashed" });
    eprintln!("{} hits {} failed-calls {} child-exit {:#x} output [{}]", mode, hits, fails, code as u32, String::from_utf8_lossy(&out.stdout).trim());
}
