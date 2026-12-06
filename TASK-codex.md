# Task: firmware service-manager crash triage

Read this file fully before acting. Work inside this repository only. You may read files under
/opt/data, but the only file you may write is `docs/crash-analysis-20261206.md`. Do not modify
patches, scripts, tests or workflows, do not run builds, and do not commit or push.

## Context

A home router runs a small C service manager (`procd`, OpenWrt) as the init process. It rebooted
twice in a week; a diagnostic build of that program now records a short report to a file when the
program hits an invalid memory access, then reboots. This is routine stability debugging of our own
device; we want to know which code path is involved and how to log more useful diagnostics next time.

- Device: rockchip/armv8, aarch64, musl 1.2.5, GCC 13.3.0, ImmortalWrt 24.10 at commit
  8f6bf3907696dc7de78d1da5e25e0fda223497e8.
- Program source pinned at 42d3937654508b04da64969f9d764ac2ec411904, plus our three local patches
  in `patches/procd/` (diagnostic report, a backport of upstream 89452657, and a backport of
  upstream 2630deeb + a68677a6).
- Build flags that matter: `-Os`, `-fno-plt`, `-fno-caller-saves`, `PKG_BUILD_FLAGS:=lto`. Frame
  pointers appear present (`stp x29,x30,[sp,#-48]!`).

## The report (verbatim, one line plus a memory map)

```
procd-crash-v1 sink=ssd signo=11 code=1 addr=0xffffa49a5152 pc=0xffffa4ba0ff8 lr=0xaaaacf523754 sp=0xffffd3c14430 fp=0xffffd3c14430 pstate=0x1000
maps-begin /proc/self/maps
aaaacf510000-aaaacf528000 r-xp 00000000 /sbin/procd
ffffa49a4000-ffffa49a5000 rw-p 00000000
ffffa49a6000-ffffa49eb000 rw-p 00000000
ffffa4b3e000-ffffa4bc8000 r-xp 00000000 /lib/libc.so
ffffd3bf4000-ffffd3c15000 rw-p 00000000 [stack]
maps-end
```

The full record is `/opt/data/logs/procd-crash.log` (readable). Two derived offsets:

- `lr - 0xaaaacf510000 = 0x13754` → inside `blobmsg_add_string`, the instruction after an indirect
  call loaded from the GOT (with `-fno-plt` this is `strlen`).
- `pc - 0xffffa4b3e000 = 0x62ff8` → inside `strlen` in musl.
- `addr` is 8-byte-unaligned and falls between two anonymous mappings, so the value handed to
  `strlen` was not a mapped address.

## What happened just before (host log, same second)

```
20:00:32 eth1: Link is Down; wan link loss; udhcpc release
20:00:32 wg_69k_docker has lost the connection
20:00:33 wg_69k_docker link down; interface up again
20:00:33-34 mwan3-hotplug called for wg_69k_docker / wan / wan6
20:00:34 the service manager rebooted
```

Three earlier reboots show the same pattern; in the current log window `eth1: Link is Down` appears
4 times and 3 of them were followed by this reboot within 2 seconds. No OOM, thermal or watchdog
lines in those windows.

## Artifacts

- `/opt/data/workspace/tinker/02-data/procd-run-46598189727/`: `procd.unstripped` (DWARF+symbols),
  `procd.packaged`, `procd-readelf.txt`, the matching IPK, `code-match.json`.
- Pristine-to-patched source clone: `/opt/data/cache/scratch/procd-src`.

## Questions

1. Which code paths in this pinned version can call `blobmsg_add_string` with a string reference
   that is no longer mapped, during interface teardown / hotplug / service stop? Read service.c,
   instance.c, trigger.c, hotplug.c and ubus.c; cite file:line and rank candidates against the
   trigger sequence and the observed call.
2. Check upstream after 42d3937 for related ownership/lifetime fixes (including openwrt/procd PR
   #68 and #69). For each, say whether it would plausibly address this and whether it applies to
   the pinned source (`git apply --check` in a scratch copy).
3. Review our diagnostic patch 900 for robustness problems: using `ERROR(...)` (stdio/log locking)
   inside a signal handler, SSD write blocking, alternate stack setup, and the optional core step.
   Flag anything that could hang the init process or spoil the report.
4. Specify a better next report format that would identify the caller and the origin of the bad
   string reference, given LTO, `-Os`, tail calls and the frame-pointer chain: which registers, how
   many bytes from sp and fp, and how to unwind offline with `aarch64-openwrt-linux-musl-addr2line -i`.
   State what cannot be recovered without a full memory dump.
5. If you have a small, concrete fix, include it as a unified diff and say which test would show it
   works. Do not apply it.

## Deliverable

`docs/crash-analysis-20261206.md`, in Chinese, under ~200 lines: evidence recap, ranked candidates
with file:line, upstream cross-check, patch review, next-report spec, confidence and what would
change your mind. No padding.
