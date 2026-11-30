# Upstream test fixtures

These are source/header fixtures for offline tests, not build outputs.

- `signal.c`: unmodified OpenWrt procd signal.c at
  `42d3937654508b04da64969f9d764ac2ec411904`:
  https://github.com/openwrt/procd/blob/42d3937654508b04da64969f9d764ac2ec411904/signal.c
  Original LGPL-2.1-or-later notice is retained in the file.
- `musl-aarch64-signal.h`: musl v1.2.5 `arch/aarch64/bits/signal.h`:
  https://git.musl-libc.org/cgit/musl/tree/arch/aarch64/bits/signal.h?h=v1.2.5
  musl licensing and copyright: https://git.musl-libc.org/cgit/musl/tree/COPYRIGHT?h=v1.2.5

`harness.c` replaces syscalls and never operates on a real PID 1.
The ELF/IPK unit fixture is built locally during each test from a trivial C
program; it is deliberately not represented as a completed OpenWrt package.
