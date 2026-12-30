// SPDX-License-Identifier: Apache-2.0
// Does this processor, under this operating system, ignore the top byte of an address?
//
// Linux turns on the processor's top-byte-ignore for user addresses, so a load, a store or a branch
// through an address with a tag in bits 63 to 56 reaches the address without it. Whether macOS on Apple
// silicon does the same is the question. The model leaves the rule out until this has run on macos-15
// (and on ubuntu-24.04-arm, where it has to say "ignored").
//
//   cc -O0 -o tag_probe tag_probe.c && ./tag_probe
//
// It prints one line for each of the four accesses, "PROBE <what> ignored" or "PROBE <what> FAULT <signal>
// at <address>", and a last line "PROBE verdict ..." that names the rule. Exit status 0 when it ran, whatever
// it found. It is built for AArch64 only.
#if !defined(__aarch64__)
#error "tag_probe.c is for AArch64"
#endif
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define TAG ((uintptr_t)0x2A << 56)

static sigjmp_buf back;
static volatile sig_atomic_t signal_seen;
static void *volatile fault_at;

static void on_fault(int number, siginfo_t *info, void *context) {
  (void)context;
  signal_seen = number;
  fault_at = info->si_addr;
  siglongjmp(back, 2);
}

// The place that a branch lands on when the tag was ignored.
static void landed(void) { siglongjmp(back, 1); }

static volatile uint64_t cell = 0x1122334455667788ull;

static void report(const char *what, int outcome) {
  if (outcome == 1 || outcome == 0)
    printf("PROBE %s ignored\n", what);
  else
    printf("PROBE %s FAULT signal %d at %p\n", what, (int)signal_seen, fault_at);
}

int main(void) {
  struct sigaction action;
  memset(&action, 0, sizeof action);
  action.sa_sigaction = on_fault;
  action.sa_flags = SA_SIGINFO | SA_NODEFER;
  sigemptyset(&action.sa_mask);
  sigaction(SIGSEGV, &action, NULL);
  sigaction(SIGBUS, &action, NULL);
  sigaction(SIGILL, &action, NULL);

  int ignored[4];
  uintptr_t data = (uintptr_t)&cell | TAG;
  uintptr_t code = (uintptr_t)&landed | TAG;

  // A load.
  int r = sigsetjmp(back, 1);
  if (r == 0) {
    uint64_t value = *(volatile uint64_t *)data;
    r = value == 0x1122334455667788ull ? 0 : 3;
  }
  ignored[0] = r == 0;
  if (r == 3) printf("PROBE load read another value\n");
  else report("data-load", r);

  // A store.
  r = sigsetjmp(back, 1);
  if (r == 0) {
    *(volatile uint64_t *)data = 0x99AABBCCDDEEFF00ull;
    r = cell == 0x99AABBCCDDEEFF00ull ? 0 : 3;
  }
  ignored[1] = r == 0;
  if (r == 3) printf("PROBE store wrote another place\n");
  else report("data-store", r);

  // BR to a tagged address; the target jumps back.
  r = sigsetjmp(back, 1);
  if (r == 0) __asm__ volatile("mov x16, %0\n\tbr x16" : : "r"(code) : "x16", "memory");
  ignored[2] = r == 1;
  report("branch-br", r);

  // RET to a tagged address.
  r = sigsetjmp(back, 1);
  if (r == 0) __asm__ volatile("mov x16, %0\n\tret x16" : : "r"(code) : "x16", "memory");
  ignored[3] = r == 1;
  report("branch-ret", r);

  const char *rule;
  if (ignored[0] && ignored[1] && ignored[2] && ignored[3]) rule = "all-ignored (the rule of Linux holds here)";
  else if (!ignored[0] && !ignored[1] && !ignored[2] && !ignored[3]) rule = "none-ignored (the model as it is is right here)";
  else rule = "mixed (the rule differs between data and code: the model needs two switches)";
  printf("PROBE verdict %s\n", rule);
  return 0;
}
