# Using Rattle for real work

This page is about Preview 4 (`v0.1.0-preview.4`). The short answer: Rattle is a research preview, it has known holes, nobody has audited it, and it is not ready for production ([README, "Status"](../README.md#status)). Some parts are usable today if you know where the guarantee ends. This page says where.

## What is proved, and who checked it

`cargo rattle prove` checks your contracts on your machine. [What "proved" means](../rattle/docs/WHAT-IS-PROVED.md) is the exact statement.

| Claim | Proved? | Checked by |
|---|---|---|
| Your contracts hold of your program's MIR, and that MIR has no undefined behavior | Yes, when `prove` says `Proved` | AnTT, on your machine. AnTT's kernel and elaborator are not themselves verified |
| The proofs of the logic and the standard library | Yes | AnTT, when the package was made; `prove` compares their hashes. `prove --recheck` checks them again from their texts |
| An executable with a verdict does only what its MIR allows, on a model of x86-64 and Linux | Yes, once for the compiler's source | AnTT, with the compiler's source. You trust that the `rattle` you run acts as that source does |
| A few parts of `stack/`: SHA-2, HMAC, HKDF, PBKDF2, ChaCha20-Poly1305, AES-GCM and the P-256 field arithmetic of `crypto`; the key schedule and the ChaCha20-Poly1305 records of `tls`; the request-head reader and the chunked decoder of `http` | Yes, about the source ([which](../stack/README.md#rules-for-a-crate-here)) | AnTT, with Bazel. The nightly run builds these proofs when `main` has changed |
| The reading of the first message in a buffer of `postgres` | Of a model written in AnTT, not of the Rust code. Test cases tie the two ([how](../stack/postgres/README.md)) | AnTT, in CI when `postgres` changes |

Nobody has audited these proofs or the checker.

**A library that `prove` accepts on its own** is not the same as a proved program. Its contracts assume what its callers give it, and code around it that is not proved can break that. Rely on a library's contracts through a proved program, or check every input at the border.

## What is tested only

- The front end, from your source to MIR. A bug there means the proof is about another program. The [threat model](../rattle/docs/THREAT_MODEL.md#known-bugs-in-the-front-end) lists known ones.
- The model of the processor and of Linux that the proofs end in.
- Everything in `stack/` that is not named above: the server, the rest of TLS (the handshake with its X25519MLKEM768 key exchange, certificates), sessions, the database clients. No outside reviewer has looked at `crypto` or `tls`.

## What is neither proved nor promised

- Time, memory use and side channels. A proved program may still run out of stack or memory and end.
- That a proved program answers in time, or at all, if it does input or output.
- Anything built without a verdict: `cargo rattle build` and `run` prove nothing and say so.
- What your contracts leave out. `ensures true` is proved by anything.

## Platforms

| Platform | Today |
|---|---|
| Linux x86-64 with AVX2 | Compile, run and prove. Proofs reach the machine code |
| Windows x86-64 | A compiler preview. Programs build, run and can be tested, with run-time checks. With a package that has a proof kit, `cargo rattle prove` proves the program for Linux, never the `.exe` |
| macOS on Apple silicon | AnTT only. No compiler package |
| Linux ARM64 and the others | See the [platform table](../README.md#platform-support) |

## Limits that matter in production

**A panic ends the whole process**, not one thread or one request. `catch_unwind` catches nothing. Run your service under something that starts it again.

- `println!` and `eprintln!` panic when the line cannot be written. A full log disk or a closed log pipe can therefore stop your service. Write logs with `writeln!` and ignore the error.
- A build without proofs stops at a bad index or an overflow (from Preview 3 on). `--unchecked` removes those checks, and then even safe code can corrupt memory.

**Building the web stack.** On Linux with Preview 4, every library in `stack/` except `lsp` builds, including `ui-state` and the five UI libraries that depend on it. The tests of `ui-state` still fail to build. [`stack/rattle.sh`](../stack/rattle.sh) lists the known failures and their reasons. The [guide’s app](../stack/GUIDE.md) builds too. Programs that use `server` need a C compiler to link. Preview 3 cannot build `server` or its dependents. These builds are unproved.

**Tools.**

- `cargo rattle test` runs the `#[test]` functions of your package, without Bazel: those in `src/`, those in `tests/` and the doc tests. It proves nothing.
- `cargo rattle prove` runs no tests, so run `cargo rattle test` as well. Of the packages that yours needs, it leaves out the `#[test]` functions and other `cfg(test)` code, and names a package that has tests or may have; `cargo rattle prove -p NAME` proves them too.
- Keep the code you prove in a package of its own.
- A proof is of the program for Linux. `cargo rattle prove` makes one on Linux, and [on Windows](../rattle/docs/windows.md#cargo-rattle-prove-on-windows) with a package that has a proof kit. There is none on macOS.

**Trust.** Do not prove or build code from somebody you do not trust on a machine that matters: we do not defend against hostile source, dependencies or build files ([threat model](../rattle/docs/THREAT_MODEL.md)). Do not share AnTT's cache, Bazel's cache or the proof cache of `cargo rattle`. For a verdict that others rely on, run `cargo rattle prove --no-cache`.

## Changes between previews

A preview can change the language, the library and the tools. Preview 4, for example, refuses some programs and commands that Preview 3 accepted ([release notes](https://github.com/rattle-foundation/rattle/releases/tag/v0.1.0-preview.4), "Before you update"). We promise no compatibility between previews. The roadmap's goal for [1.0](../ROADMAP.md#later-a-language-others-can-depend-on) is that code which builds with 1.0 builds with every later 1.x; that is a goal and not a release we have made.

So: pin the version, read the release notes before you move, and build and prove again after you do. Earlier versions stay installed beside the new one.

## Pin a version, check the download, build it again

```sh
curl -fsSL https://rattlefoundation.org/install.sh | sh -s -- --version v0.1.0-preview.4
```

The script checks the download against the release's `SHA256SUMS`. By hand:

```sh
sha256sum --check --ignore-missing SHA256SUMS
```

Nothing is signed: a checksum shows that a file is the one published, not who made it. Keep the checksum you checked in your own repository, so that a changed file is noticed.

You can also name the compiler in a `rattle-toolchain.toml` beside `Rattle.json`; `cargo rattle toolchain install` then fetches its own copy, apart from the one of the install script ([`cargo rattle`](../stack/cargo-rattle/README.md)).

To check that the package is what the source builds, build `rattle` from the release commit, with the version and commit set as [building from source](../rattle/README.md#building-from-source) says, and compare it with the `rattle` in the package. It takes hours. For example, the compiler of Preview 2 was built again [on a second machine](../rattle/docs/bootstrap-linux.md).

## Security faults

Report them in private, through a [security advisory](https://github.com/rattle-foundation/rattle/security/advisories/new) or the address in [SECURITY.md](../SECURITY.md). We try to reply within a week. Fixed faults are [published as advisories](https://github.com/rattle-foundation/rattle/security/advisories); Preview 3 mended those of Previews 1 and 2 that are listed there, and Preview 4 has more security fixes, so update. The release notes say that some points reported in private are still open. We have no published figure for how fast we have answered.

## Would we use it?

| For | Our answer today |
|---|---|
| A small, pure core of a system (limits, counters, state changes, parsing) with contracts, proved apart and called from your program | Yes, if you read the contracts and check inputs where the core is called from code that is not proved |
| An internal tool or service on Linux that may stop and start again, with no hostile input | Yes, with the version pinned and tests of your own |
| A service that faces the internet, on the HTTP and TLS code of `stack/` | No. That code is mostly unproved and unreviewed |
| Secrets, payments, safety or anything whose failure hurts somebody | No |
| A product that must build unchanged next year | No. Previews promise no compatibility |
| A proved program that runs on Windows or macOS | No. Proofs are of the program for Linux |

The [threat model](../rattle/docs/THREAT_MODEL.md) is the longer version of all of this. If something here is wrong or missing, [open an issue](https://github.com/rattle-foundation/rattle/issues).
