# Constrained procd build

All upstream line references below are to ImmortalWrt commit
`8f6bf3907696dc7de78d1da5e25e0fda223497e8`, inspected from the upstream source
archive. For example, [include/subdir.mk](https://github.com/immortalwrt/immortalwrt/blob/8f6bf3907696dc7de78d1da5e25e0fda223497e8/include/subdir.mk#L74).
The supplied `/opt/data/cache/scratch/xgp-build-46420649577/0_package.txt`
was absent here (the targeted `rg` returned 2); the failure excerpt in TASK-ci.md
is supplied evidence, not a log independently recovered in this run.

## Why a specific compile target enters unrelated sources

* `include/toplevel.mk:78-90` scans package metadata and generates
  `tmp/.packagedeps`. Lines 230-239 forward the requested target to the inner
  make; they do not substitute a global package compile target.
* `scripts/package-metadata.pl:398-405` iterates **every binary package in each
  source**, without filtering that loop by its selected configuration. Lines
  406-435 skip `@` constraints, remove `+`, resolve providers, and collect source
  compile dependencies. A unique provider is unconditional; multiple providers
  are gated by their package selection (428-430). Lines 467-512 add explicit
  source build dependencies and emit the combined source compile variable.
* `package/Makefile:13-18` includes that generated file and defines the source
  directory sets. Line 174 instantiates `subdir`. `include/subdir.mk:65-79`
  turns each source compile variable into actual make prerequisites, then
  recurses into that source. This is dependency traversal, not a promise to
  compile only the selected binary or only its selected siblings.
* Concrete ncurses path: `package/system/procd/Makefile:78-82` defines the
  unselected sibling `uxc` with unconditional `+blockd`. Its provider is fstools
  (`package/system/fstools/Makefile:88-92`). That source has
  `PKG_BUILD_DEPENDS := util-linux` at line 26. The util-linux source includes
  `cal` with `+libncurses` (`package/utils/util-linux/Makefile:156-160`). The
  union makes this a dependency even with cal and uxc unselected.
* Concrete GPIO path: the same blockd has `+kmod-fs-autofs4` at fstools line 92,
  resolving to `package/kernel/linux`. That source scans every target's module
  file (`package/kernel/linux/Makefile:15-17,76-77`), including
  `target/linux/x86/modules.mk:156-161`: its meraki-mx100 package depends on
  `+kmod-gpio-button-hotplug`. The `@TARGET_x86` constraint is skipped by the
  dependency generator; it does not suppress this source dependency. Thus even
  this rockchip-specific compile request can reach GPIO through the union.
* Device defaults are a separate problem: `target/linux/rockchip/Makefile:18-19`
  unconditionally adds GPIO. `scripts/target-metadata.pl:250,310` emits DEFAULT
  selections; `scripts/package-metadata.pl:306-309` emits each package's
  `default y if DEFAULT_...`. Removing input PACKAGE/DEFAULT lines leaves those
  defaults effective. Explicit package `n` values override defaults.
* `include/kernel.mk:197-200` adds `$(LINUX_DIR)/.config` to the kernel package
  built stamp. `include/package.mk:118,240-241` defines/uses that stamp.
  `include/kernel-build.mk:128-130` invokes kernel configuration;
  `include/kernel-defaults.mk:113-127` generates `.config`. Tools and toolchain
  installation do not perform that stage.

## Choice and fail-closed boundaries

Use approach 3: explicit package pruning plus an ordered source build with
`NO_DEPS=1`. Approach 1's configuration pruning alone cannot remove dependencies
of unselected siblings from the generated source union. Kernel preparation
(approach 2) would accommodate unnecessary work rather than constrain it.

`include/subdir.mk:69,74` expressly omits source prerequisites and common compile
prerequisites when NO_DEPS is nonempty. This permits a bounded list of source
compile invocations. Each invocation is separate, so make cannot run a consumer
before its dependencies. Tools and toolchain retain their normal dependencies.
The toolchain install prepares target staging; package install rules create their
output directories. No kernel or image target is invoked.

First defconfig generates `tmp/.config-package.in`. Then enumerate every PACKAGE
symbol, explicitly disable every symbol outside the fixed allowlist, and run
second defconfig. Assert exactly the allowed packages are `y`, and no others are
`y` **or `m`**, including both `kmod-` and `kmod_` names. Missing inventory entries,
missing required selections, bulk selection modes, SDK/IB/DEVELOPER modes, ABI
drift, or loss of DEBUG/GNU strip abort before compilation. Recheck the final
config before tools and before every source compile. Pass `DEVELOPER=` to package
make invocations so the package packing rules cannot emit unselected siblings
(`include/package-pack.mk:120-126`).

The selected binary packages are procd, procd-ujail, procd-seccomp, libc, libgcc,
libubox, libubus, libudebug, libblobmsg-json, libjson-c, libjson-script, jshn, ubus,
ubusd, ubox, and libuci. Procd's declarations are at
`package/system/procd/Makefile:40-75`; ubox also needs libuci
(`package/system/ubox/Makefile:21-24`). Lua is a source build dependency of
libubox (`package/libs/libubox/Makefile:20`); it stages development files without
selecting additional Lua IPKs (`include/package.mk:277-279` and
`package/utils/lua/Makefile:148-160`). Its pinned `100-no_readline.patch` disables
readline, so this source does not require target ncurses/readline.

## Command sequence

Entrypoint remains `python3 scripts/package_forensics.py build --package procd`.
It clones/checks the exact pin, checks sources, and applies existing patches.
It writes the seed, runs `make defconfig`, writes the explicit package negations,
runs `make defconfig` again, validates and archives the result. Then:

```sh
make -j2 V=s tools/install
make -j2 V=s toolchain/install
# Each source below gets its own invocation, in this order:
make -j2 V=s NO_DEPS=1 DEVELOPER= package/libs/toolchain/compile
make -j2 V=s NO_DEPS=1 DEVELOPER= package/utils/lua/compile
make -j2 V=s NO_DEPS=1 DEVELOPER= package/libs/libjson-c/compile
make -j2 V=s NO_DEPS=1 DEVELOPER= package/libs/libubox/compile
make -j2 V=s NO_DEPS=1 DEVELOPER= package/system/ubus/compile
make -j2 V=s NO_DEPS=1 DEVELOPER= package/libs/udebug/compile
make -j2 V=s NO_DEPS=1 DEVELOPER= package/system/uci/compile
make -j2 V=s NO_DEPS=1 DEVELOPER= package/system/ubox/compile
make -j2 V=s NO_DEPS=1 DEVELOPER= package/system/procd/compile
```

Keep `check_sources`, `check_config`, and `collect` intact. Collection still
requires the expected IPK identity/dependency ABIs, matching AArch64 executable
segments and entry address, and unstripped DWARF/symbol tables.

## Validation and remaining uncertainty

Offline tests exercise pruning, unexpected y/m selections, missing dependencies,
bulk modes, inventory failure, second-pass rejection, and ordered invocations.
A GNU make test uses an exact copy of the pinned `include/subdir.mk` at
`tests/fixtures/single-package/subdir.mk` to demonstrate that a source dependency
runs normally and is excluded with NO_DEPS. These are configuration and make
semantics tests, not evidence of a completed upstream compilation.

The original 13 tests passed (exit 0). During development test-suite runs
returned 1 because of errors in the new make harness; those were corrected.
The final `python3 -m unittest discover -s tests -v` passed all 19 tests
(exit 0); `git diff --check` also returned 0.

Attempting upstream `make defconfig` returned 2 at host prerequisite checks
(missing ncurses headers, rsync, patch, awk, unzip, bzip2, wget, file). A diagnostic
retry with FORCE=1 also returned 2 at the nested prerequisite check. No target
compilation or full image build was run. The downloaded inspection tree was
removed after inspection, leaving only the deliberate test fixture.

Expected runner budget: roughly 30-50 minutes cold for tools/toolchain plus the
small source list on a suitable runner, with downloads and CPU speed dominating;
this is an estimate, not measured evidence. The under-one-hour goal, actual
second-pass Kconfig resolution, complete source build order, successful package
collection, and artifact usability still require a clean runner build. Target
runtime behavior requires separate router testing. Neither is claimed here.
