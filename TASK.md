# Task: analyse a procd SIGSEGV captured on a live router

Read this file fully before acting. Work only inside this repository. You may read files anywhere
under /opt/data, but the only file you may write is `docs/crash-analysis-20261206.md`.
Do not modify patches, scripts, tests, workflows or any host file. Do not run builds. Do not contact
the router. Do not push or commit.

## Deployment facts

- Device: XGPv3 router, rockchip/armv8, aarch64, musl 1.2.5, GCC 13.3.0, ImmortalWrt 24.10 tree at
  commit 8f6bf3907696dc7de78d1da5e25e0fda223497e8.
- procd source pinned at 42d3937654508b04da64969f9d764ac2ec411904 in the running firmware.
- The running procd is that pin plus three local patches in `patches/procd/`:
  - `900-crash-forensics.patch` — crash handler writes signo/code/addr, PC/LR/SP/FP/PSTATE and
    /proc/self/maps to an SSD file, then reboots as before. Optional core via marker file.
  - `901-service-trigger-free.patch` — backport of upstream 89452657 (free a deleted service's
    trigger immediately).
  - `902-instance-param-type-guards.patch` — backport of upstream 2630deeb + a68677a6 (skip
    non-string entries in respawn/watchdog arrays).
- The binary that crashed is exactly the shipped one; its symbols are available.

## Captured crash record (verbatim)

```
procd: Rebooting as procd has crashed
procd-crash-v1 rebooting sink=ssd signo=11 code=1 addr=0xffffa49a5152 pc=0xffffa4ba0ff8 lr=0xaaaacf523754 sp=0xffffd3c14430 fp=0xffffd3c14430 pstate=0x1000
maps-begin /proc/self/maps
aaaacf510000-aaaacf528000 r-xp 00000000 b3:03 661896 /sbin/procd
aaaacf53e000-aaaacf540000 r--p 0001e000 b3:03 661896 /sbin/procd
aaaacf540000-aaaacf541000 rw-p 00020000 b3:03 661896 /sbin/procd
aaaaeca7f000-aaaaeca80000 ---p 00000000 00:00 0 [heap]
aaaaeca80000-aaaaeca83000 rw-p 00000000 00:00 0 [heap]
ffffa49a4000-ffffa49a5000 rw-p 00000000 00:00 0
ffffa49a6000-ffffa49eb000 rw-p 00000000 00:00 0
ffffa49eb000-ffffa49ef000 rw-p 00000000 00:00 0
ffffa49ef000-ffffa49f0000 r--s 00000000 b3:03 660282 /usr/share/zoneinfo/Asia/Shanghai
ffffa49f0000-ffffa4a02000 rw-p 00000000 00:00 0
ffffa4a02000-ffffa4a17000 rw-s 00000000 00:16 21 /tmp/shm/udebug.gNhham (deleted)
ffffa4a17000-ffffa4a27000 rw-s 00005000 00:16 21 /tmp/shm/udebug.gNhham (deleted)
ffffa4a27000-ffffa4ba56000 r-xp ... /lib/libgcc_s.so.1, libudebug.so, libjson_script.so.20240329,
  libblobmsg_json.so.20240329, libjson-c.so.5.4.0, libubus.so.20250102, libubox.so.20240329, libc.so
ffffa4b3e000-ffffa4bc8000 r-xp 00000000 b3:02 1158 /lib/libc.so
ffffd3bf4000-ffffd3c15000 rw-p 00000000 00:00 0 [stack]
maps-end (may be truncated)
```

(Abbreviated maps; the complete record is `/opt/data/logs/procd-crash.log`, readable.)

Derived from the two bases:

- `lr - 0xaaaacf510000 = 0x13754` → inside `blobmsg_add_string`, the instruction after an indirect
  call `blr x1` where `x1` was loaded from the GOT (the build uses `-fno-plt`, so this is `strlen`).
- `pc - 0xffffa4b3e000 = 0x62ff8` → inside libc's `strlen` (musl word-at-a-time; the first
  misaligned byte read is at `s` itself).
- `addr` is 8-byte-unaligned and lies in a hole between two anonymous mappings, so the value passed
  to `strlen` was already an unmapped address.

## Timeline (host log, `Sun Dec  6`)

```
20:00:32 rk_gmac-dwmac fe2a0000.ethernet eth1: Link is Down
20:00:32 netifd: Interface 'wan' has link connectivity loss; udhcpc SIGTERM/release
20:00:32 netifd: Interface 'wg_69k_docker' has lost the connection
20:00:33 netifd: Network device 'wg_69k_docker' link is down; Interface ... now down
20:00:33 netifd: Interface 'wg_69k_docker' is setting up now
20:00:33-34 mwan3-hotplug: hotplug called on wg_69k_docker / wan / wan6 before mwan3 has been set up
20:00:34 daemon.err procd: Rebooting as procd has crashed
```

The same pattern precedes the three earlier crashes (2026-11-21, 11-29, 11-30). In the current log
window, `eth1: Link is Down` appears 4 times and 3 of them crashed procd within 2 seconds. No OOM,
thermal, panic or watchdog lines in those windows.

## Artifacts

- `/opt/data/workspace/tinker/02-data/procd-run-46598189727/` contains `procd.unstripped`
  (DWARF + symtab, 620 KB), `procd.packaged`, `procd-readelf.txt`, `procd_..._aarch64_generic.ipk`,
  `code-match.json`, `package-control.txt`.
- A pristine-to-patched source clone: `/opt/data/cache/scratch/procd-src` (branch at 42d3937 with the
  three patches applied). If it is missing, read the patches and fetch sources as needed.
- Build flags that matter: procd is built with `-Os`, `-fno-plt`, `-fno-caller-saves`, and
  `PKG_BUILD_FLAGS:=lto`; frame pointers appear present in the disassembly (`stp x29,x30,[sp,#-48]!`).

## Questions to answer

1. **Which code paths can pass a dangling/unmapped string pointer into `blobmsg_add_string` during
   interface teardown / ubus hotplug / service stop in this pinned procd?** Read the actual source
   (service.c, instance.c, trigger.c, hotplug.c, ubus.c) and cite file:line. Rank candidates by how
   well they fit the trigger (eth1 down → wan/wg down → hotplug storm), the argument (`strlen` of a
   heap pointer), and the observed state (`sp == fp` inside `blobmsg_add_string`).
2. **Cross-check upstream.** List commits/PRs after 42d3937 that touch these paths, especially
   ownership of `service->data` / `blobmsg_list` strings, trigger handling, and PR #68/#69 in
   openwrt/procd. For each, say whether it plausibly fixes this crash and whether it applies to
   pinned source (verify with `git apply --check` in a scratch copy if useful).
3. **Review our patch 900 for correctness risks**: calling `ERROR(...)` from a SIGSEGV handler
   (stdio/ulog locks), `crash_report` behaviour when the SSD write blocks, altstack setup, and the
   optional core path (`setrlimit` + `SIG_DFL` + `raise`). Call out anything that could hang PID1 or
   corrupt evidence.
4. **Specify the next capture format** that would pin the caller and the pointer's owner, given LTO,
   `-Os`, tail calls and the existing frame-pointer chain. Concretely: which registers, how many
   bytes from sp and fp, and how to unwind offline with `aarch64-openwrt-linux-musl-addr2line -i`.
   Note what cannot be recovered without a core dump.
5. If you have a concrete, minimal fix proposal, include it as a unified diff in the document and
   state what test would prove it. Do not apply it.

## Deliverable

`docs/crash-analysis-20261206.md`, in Chinese, with: evidence recap, ranked hypotheses with
file:line citations, upstream cross-check table, patch review findings, next-capture spec, and
confidence plus what evidence would change your mind. Keep it under ~200 lines. Do not pad.
