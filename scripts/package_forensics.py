#!/usr/bin/env python3
"""Constrained source build; no image, install, SDK, signing key export or Release."""
import argparse
import hashlib
import io
import json
import pathlib
import re
import shutil
import struct
import subprocess
import tarfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
UPSTREAM = '8f6bf3907696dc7de78d1da5e25e0fda223497e8'
PROCD = '42d3937654508b04da64969f9d764ac2ec411904'
UHTTPD = '93b05e0b65d91c23c5aa8fdde378df1f174ec71d'
UHTTPD_VERSION = '2026.11.05~93b05e0b-r2'
# uhttpd package as shipped by the pinned 24.10 tree, and the fixed source
# (GHSA-788h-w5m4-j5xv and every uhttpd commit up to 2026-11-05).
UHTTPD_BASELINE = {
    'PKG_SOURCE_DATE': '2025-07-06',
    'PKG_SOURCE_VERSION': '7e64e8bad2415cec0a6d9770ec379db54273c7a7',
    'PKG_MIRROR_HASH': '61a7ad046f31f229f6a8620b890e448c5df397391edb5f7bd2a84446486eaff4',
    'PKG_RELEASE': '4',
}
UHTTPD_FIXED = {
    'PKG_SOURCE_DATE': '2026-11-05',
    'PKG_SOURCE_VERSION': UHTTPD,
    'PKG_MIRROR_HASH': '8305c6d4c63aa3c8f6471c55256a378dd9ee3b2898e0b3c096540ba4ec23f2db',
    'PKG_RELEASE': '2',
}
BASELINE = {
    'package/system/procd/Makefile': {'PKG_SOURCE_VERSION': PROCD, 'PKG_SOURCE_DATE': '2024-12-22'},
    'package/libs/libubox/Makefile': {'PKG_SOURCE_VERSION': '49056d178f42da98048a5d4c23f83a6f6bc6dd80', 'PKG_SOURCE_DATE': '2025-07-23', 'PKG_SOURCE_DATE_ABI': '2024-03-29', 'PKG_RELEASE': '1'},
    'package/system/ubus/Makefile': {'PKG_SOURCE_VERSION': '60e04048a0e2f3e33651c19e62861b41be4c290f', 'PKG_SOURCE_DATE': '2025-10-17', 'PKG_SOURCE_DATE_ABI': '2025-01-02', 'PKG_RELEASE': '1'},
    'package/libs/udebug/Makefile': {'PKG_SOURCE_VERSION': 'edeb4d6dc690acb476a47e6b11633b5632b08437', 'PKG_SOURCE_DATE': '2025-08-24'},
    'package/libs/libjson-c/Makefile': {'PKG_VERSION': '0.18', 'PKG_RELEASE': '1'},
    'toolchain/musl/common.mk': {'PKG_VERSION': '1.2.5'},
    'package/libs/toolchain/Makefile': {'PKG_RELEASE': '4'},
}
ABI_CONFIG = {
    'CONFIG_TARGET_rockchip': 'y', 'CONFIG_TARGET_rockchip_armv8': 'y',
    'CONFIG_TARGET_rockchip_armv8_DEVICE_nlnet_xiguapi-v3': 'y',
    'CONFIG_TARGET_ARCH_PACKAGES': '"aarch64_generic"', 'CONFIG_ARCH': '"aarch64"',
    'CONFIG_USE_MUSL': 'y', 'CONFIG_LIBC': '"musl"', 'CONFIG_GCC_VERSION': '"13.3.0"',
    'CONFIG_PKG_ASLR_PIE_REGULAR': 'y', 'CONFIG_PKG_CC_STACKPROTECTOR_REGULAR': 'y',
    'CONFIG_PKG_FORTIFY_SOURCE_1': 'y', 'CONFIG_PKG_RELRO_FULL': 'y',
    'CONFIG_KERNEL_NAMESPACES': 'y', 'CONFIG_KERNEL_SECCOMP': 'y', 'CONFIG_USE_SECCOMP': 'y',
    'CONFIG_PACKAGE_procd': 'y', 'CONFIG_PACKAGE_procd-ujail': 'y', 'CONFIG_PACKAGE_procd-seccomp': 'y',
    'CONFIG_TARGET_INIT_PATH': '"/usr/sbin:/usr/bin:/sbin:/bin"',
}


def run(args, cwd=None):
    return subprocess.check_output([str(x) for x in args], cwd=cwd, text=True).strip()


def validate_package(name):
    if name not in ('procd', 'uhttpd'):
        raise ValueError('package allowlist contains only procd, uhttpd')
    return name


def assignments(path):
    return dict(re.findall(r'^([A-Za-z0-9_-]+)\s*:?=\s*([^\n]*?)\s*$', path.read_text(), re.M))


def check_sources(tree):
    for rel, expected in BASELINE.items():
        path = tree / rel
        if not path.is_file():
            raise ValueError(f'baseline source missing: {rel}')
        actual = assignments(path)
        for key, value in expected.items():
            if actual.get(key) != value:
                raise ValueError(f'baseline mismatch: {rel} {key}: {actual.get(key)!r} != {value!r}')
    if 'ABI_VERSION:=5' not in (tree / 'package/libs/libjson-c/Makefile').read_text():
        raise ValueError('baseline libjson-c ABI must be 5')


def check_config(path):
    actual = assignments(path)
    for key, value in ABI_CONFIG.items():
        if actual.get(key) != value:
            raise ValueError(f'config ABI mismatch: {key}: {actual.get(key)!r} != {value!r}')
    if actual.get('CONFIG_PACKAGE_procd-selinux') == 'y' or actual.get('CONFIG_USE_APK') == 'y':
        raise ValueError('only non-SELinux IPK variant is supported')
    return actual


def apply_patch(tree):
    if run(['git', 'rev-parse', 'HEAD'], tree) != UPSTREAM:
        raise ValueError('patch requires exact pinned ImmortalWrt commit')
    check_sources(tree)
    dest_dir = tree / 'package/system/procd/patches'
    dest_dir.mkdir(parents=True, exist_ok=True)
    # Ordered set: forensics dumper first, then the small upstream backports.
    for patch in sorted((ROOT / 'patches/procd').glob('*.patch')):
        dest = dest_dir / patch.name
        if dest.exists() and dest.read_bytes() != patch.read_bytes():
            raise ValueError(f'conflicting procd patch already present: {patch.name}')
        shutil.copyfile(patch, dest)
    makefile = tree / 'package/system/procd/Makefile'
    text = makefile.read_text()
    if 'PKG_RELEASE:=1\n' not in text:
        raise ValueError('unexpected procd release; refusing ambiguous patch application')
    makefile.write_text(text.replace('PKG_RELEASE:=1\n', 'PKG_RELEASE:=1.forensics1\n', 1))
    # Image builds also carry the fixed uhttpd source (GHSA-788h-w5m4-j5xv):
    # otherwise a sysupgrade would silently downgrade back to 2025-07-06.
    bump_uhttpd(tree)


def bump_uhttpd(tree):
    """Move only the uhttpd source to the fixed 2026-11-05 commit in a fresh build tree."""
    if run(['git', 'rev-parse', 'HEAD'], tree) != UPSTREAM:
        raise ValueError('uhttpd bump requires exact pinned ImmortalWrt commit')
    check_sources(tree)
    makefile = tree / 'package/network/services/uhttpd/Makefile'
    if not makefile.is_file():
        raise ValueError('uhttpd Makefile missing from pinned tree')
    actual = assignments(makefile)
    for key, value in UHTTPD_BASELINE.items():
        if actual.get(key) != value:
            raise ValueError(f'baseline mismatch: uhttpd {key}: {actual.get(key)!r} != {value!r}')
    text = makefile.read_text()
    for key, value in UHTTPD_FIXED.items():
        text, n = re.subn(rf'^{key}:=.*$', f'{key}:={value}', text, count=1, flags=re.M)
        if n != 1:
            raise ValueError(f'uhttpd Makefile missing {key}')
    makefile.write_text(text)
    fixed = assignments(makefile)
    for key, value in UHTTPD_FIXED.items():
        if fixed.get(key) != value:
            raise ValueError(f'uhttpd bump readback failed: {key}')


def one(paths, label):
    paths = list(paths)
    if len(paths) != 1:
        raise ValueError(f'expected exactly one {label}, found {len(paths)}: {paths}')
    return paths[0]


def tar_member(data, name):
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as archive:
        member = one((m for m in archive.getmembers() if m.name.removeprefix('./') == name), name)
        if not member.isfile():
            raise ValueError(f'non-regular archive member {name}')
        return archive.extractfile(member).read()


def ipk_members(path):
    """OpenWrt IPKs are outer tar.gz; also accept standard Debian ar format."""
    data = path.read_bytes()
    if data.startswith(b'!<arch>\n'):
        names = run(['ar', 't', path]).splitlines()
        return {name: subprocess.check_output(['ar', 'p', str(path), name]) for name in names}
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as archive:
        return {m.name.removeprefix('./'): archive.extractfile(m).read()
                for m in archive.getmembers() if m.isfile()}


def executable_segments(data):
    """Match address-bearing code even if sstrip removed the section table."""
    if data[:6] != b'\x7fELF\x02\x01':
        raise ValueError('expected ELF64 little endian')
    elf_type, machine = struct.unpack_from('<HH', data, 16)
    if machine != 183 or elf_type != 3:
        raise ValueError('expected AArch64 PIE (ET_DYN)')
    entry, phoff = struct.unpack_from('<QQ', data, 24)
    phentsize, phnum = struct.unpack_from('<HH', data, 54)
    # GNU strip rewrites only these ELF section-table header fields inside a
    # LOAD that may also be executable on AArch64. They are not runtime code.
    normalized = bytearray(data)
    normalized[40:48] = b'\0' * 8  # e_shoff
    normalized[58:64] = b'\0' * 6  # e_shentsize/e_shnum/e_shstrndx
    result = []
    for i in range(phnum):
        kind, flags, offset, vaddr, _, filesz, memsz, _ = struct.unpack_from('<IIQQQQQQ', data, phoff + i * phentsize)
        if kind == 1 and flags & 1:
            segment = normalized[offset:offset + filesz]
            if len(segment) != filesz:
                raise ValueError('truncated executable segment')
            result.append((vaddr, filesz, memsz, hashlib.sha256(segment).hexdigest()))
    if not result:
        raise ValueError('missing executable PT_LOAD')
    return entry, result


def collect(tree, out, package='procd'):
    if package == 'uhttpd':
        return collect_uhttpd(tree, out)
    ipk = one(tree.glob('bin/**/procd_*.ipk'), 'procd IPK')
    symbols = one(tree.glob('build_dir/target-*/procd-*/**/ipkg-install/usr/sbin/procd'), 'unstripped procd')
    members = ipk_members(ipk)
    control = tar_member(one((v for k, v in members.items() if k.startswith('control.tar')), 'control archive'), 'control').decode()
    fields = dict(re.findall(r'^([\w-]+): (.*)$', control, re.M))
    if fields.get('Package') != 'procd' or fields.get('Architecture') != 'aarch64_generic' or fields.get('Version') != '2024.12.22~42d39376-r1.forensics1':
        raise ValueError(f'incompatible procd package identity: {fields}')
    deps = fields.get('Depends', '')
    for required in ['libc', 'libubox20240329', 'libubus20250102', 'libudebug', 'libjson-c5']:
        if required not in [x.strip().split(' ')[0] for x in deps.split(',')]:
            raise ValueError(f'package dependency ABI missing {required}: {deps}')
    binary = tar_member(one((v for k, v in members.items() if k.startswith('data.tar')), 'data archive'), 'sbin/procd')
    debug_bytes = symbols.read_bytes()
    if executable_segments(binary) != executable_segments(debug_bytes):
        raise ValueError('IPK and unstripped executable code/address layout DO NOT MATCH')
    readelf = one(tree.glob('staging_dir/toolchain-*/bin/aarch64-openwrt-linux-musl-readelf'), 'target readelf')
    sections = run([readelf, '-SW', symbols])
    if '.debug_info' not in sections or '.symtab' not in sections:
        raise ValueError('missing DWARF or symbol table; refusing symbol-less artifact')
    shutil.copy2(ipk, out / ipk.name)
    shutil.copy2(symbols, out / 'procd.unstripped')
    (out / 'procd.packaged').write_bytes(binary)
    (out / 'package-control.txt').write_text(control)
    (out / 'procd-readelf.txt').write_text(run([readelf, '-h', '-l', '-n', '-SW', symbols]) + '\n')
    (out / 'code-match.json').write_text(json.dumps({'entry_and_executable_segments': executable_segments(binary)}, indent=2) + '\n')
    return fields


def uhttpd_ipk(tree, pattern, name, deps_prefixes):
    ipk = one(tree.glob(pattern), f'{name} IPK')
    members = ipk_members(ipk)
    control = tar_member(one((v for k, v in members.items() if k.startswith('control.tar')), 'control archive'), 'control').decode()
    fields = dict(re.findall(r'^([\w-]+): (.*)$', control, re.M))
    if fields.get('Package') != name or fields.get('Architecture') != 'aarch64_generic' or fields.get('Version') != UHTTPD_VERSION:
        raise ValueError(f'incompatible {name} package identity: {fields}')
    deps = fields.get('Depends', '')
    names = [x.strip().split(' ')[0] for x in deps.split(',')]
    for prefix in deps_prefixes:
        if not any(x == prefix or x.startswith(prefix) for x in names):
            raise ValueError(f'{name} dependency ABI missing {prefix}: {deps}')
    return ipk, members, control, fields


def collect_uhttpd(tree, out):
    """Collect uhttpd + uhttpd-mod-ubus IPKs and prove their binaries match the unstripped ELF."""
    ipk, members, control, fields = uhttpd_ipk(tree, 'bin/**/uhttpd_*_aarch64_generic.ipk', 'uhttpd',
                                               ['libc', 'libubox', 'libblobmsg-json', 'libjson-script', 'libjson-c'])
    mod_ipk, mod_members, mod_control, mod_fields = uhttpd_ipk(
        tree, 'bin/**/uhttpd-mod-ubus_*_aarch64_generic.ipk', 'uhttpd-mod-ubus',
        ['uhttpd', 'libubus', 'libblobmsg-json'])
    readelf = one(tree.glob('staging_dir/toolchain-*/bin/aarch64-openwrt-linux-musl-readelf'), 'target readelf')
    pairs = [
        ('uhttpd', members, 'usr/sbin/uhttpd', 'uhttpd'),
        ('uhttpd_ubus.so', mod_members, 'usr/lib/uhttpd_ubus.so', 'uhttpd_ubus.so'),
    ]
    code_match = {}
    for label, files, member, debug_rel in pairs:
        data_tar = one((v for k, v in files.items() if k.startswith('data.tar')), 'data archive')
        binary = tar_member(data_tar, member)
        # CMake package: the unstripped build artifact sits at the source root.
        debug = one(tree.glob(f'build_dir/target-*/uhttpd-*/{debug_rel}'), f'unstripped {label}')
        debug_bytes = debug.read_bytes()
        if executable_segments(binary) != executable_segments(debug_bytes):
            raise ValueError(f'IPK and unstripped {label} executable code/address layout DO NOT MATCH')
        sections = run([readelf, '-SW', debug])
        if '.debug_info' not in sections or '.symtab' not in sections:
            raise ValueError(f'missing DWARF or symbol table for {label}; refusing symbol-less artifact')
        shutil.copy2(debug, out / f'{label}.unstripped')
        (out / f'{label}.packaged').write_bytes(binary)
        (out / f'{label}-readelf.txt').write_text(run([readelf, '-h', '-l', '-n', '-SW', debug]) + '\n')
        code_match[label] = executable_segments(binary)
    shutil.copy2(ipk, out / ipk.name)
    shutil.copy2(mod_ipk, out / mod_ipk.name)
    (out / 'uhttpd-control.txt').write_text(control)
    (out / 'uhttpd-mod-ubus-control.txt').write_text(mod_control)
    (out / 'code-match.json').write_text(json.dumps({'entry_and_executable_segments': code_match}, indent=2) + '\n')
    return {'uhttpd': fields, 'uhttpd-mod-ubus': mod_fields}


# Target packages needed by procd and its two diagnostic helpers. Lua is a
# source build dependency of libubox, not an additional installed package.
BUILD_PACKAGES = frozenset("""libc libgcc libubox libubus libudebug
    libblobmsg-json libjson-c libjson-script jshn ubus ubusd ubox libuci
    libmd libucode procd procd-ujail procd-seccomp""".split())
# The rockchip target profile forces its boot firmware images on in every
# configuration; they cannot be negated from .config. They are never in
# BUILD_TARGETS, so tolerating them here cannot pull extra compilation in.
ALLOWED_EXTRAS = frozenset({'trusted-firmware-a-rk3568', 'u-boot-xiguapi-v3-rk3568'})
BUILD_TARGETS = (
    'package/libs/toolchain/compile',
    'package/utils/lua/compile',
    'package/libs/libjson-c/compile',
    'package/libs/libubox/compile',
    'package/system/ubus/compile',
    # udebug's CMake looks for ucode.h; libucode supplies it and needs libmd.
    'package/libs/libmd/compile',
    'package/utils/ucode/compile',
    'package/libs/udebug/compile',
    'package/system/uci/compile',
    'package/system/ubox/compile',
    'package/system/procd/compile',
)
# uhttpd only needs the shared prefix (libubox/ubus/json-c/...) plus ustream-ssl
# headers (PKG_BUILD_DEPENDS=ustream-ssl), which need OpenSSL staged first.
UHTTPD_TARGETS = tuple(t for t in BUILD_TARGETS if t != 'package/system/procd/compile') + (
    'package/libs/openssl/compile',
    'package/libs/ustream-ssl/compile',
    'package/network/services/uhttpd/compile',
)
# Procd symbols stay selected because the pinned ABI config check requires
# them, but the uhttpd plan neither compiles nor packages procd.
UHTTPD_PACKAGES = frozenset(set(BUILD_PACKAGES) | {
    'libopenssl', 'libopenssl-conf', 'libopenssl-legacy', 'libustream-openssl',
    'uhttpd', 'uhttpd-mod-ubus',
})


def build_plan(package):
    if package == 'procd':
        return BUILD_PACKAGES, BUILD_TARGETS
    if package == 'uhttpd':
        return UHTTPD_PACKAGES, UHTTPD_TARGETS
    raise ValueError(f'no build plan for {package}')


def package_build_config(text, package_symbols=None, package='procd'):
    """Keep ABI settings; explicitly negate defaults once metadata is available."""
    packages, _ = build_plan(package)
    lines = [line for line in text.splitlines()
             if not re.search(r'CONFIG_(PACKAGE_|DEFAULT_|FEED_|DEBUG\b|GDB\b|USE_STRIP\b|USE_SSTRIP\b|SSTRIP_|ALL\b|ALL_KMODS\b|ALL_NONSHARED\b|BUILDBOT\b|SDK\b|IB\b|DEVELOPER\b)', line)]
    lines += ['CONFIG_DEBUG=y', 'CONFIG_USE_STRIP=y',
              '# CONFIG_USE_SSTRIP is not set', '# CONFIG_GDB is not set']
    lines += [f'# CONFIG_{name} is not set' for name in
              ('ALL', 'ALL_KMODS', 'ALL_NONSHARED', 'BUILDBOT', 'SDK', 'IB', 'DEVELOPER')]
    if package_symbols is not None:
        missing = packages - set(package_symbols)
        if missing:
            raise ValueError(f'package metadata missing required symbols: {sorted(missing)}')
        lines += [f'# CONFIG_PACKAGE_{name} is not set'
                  for name in sorted(set(package_symbols) - packages - ALLOWED_EXTRAS)]
    lines += [f'CONFIG_PACKAGE_{name}=y' for name in sorted(packages)]
    return '\n'.join(lines) + '\n'


def check_package_build_config(path, package='procd'):
    packages, _ = build_plan(package)
    actual = check_config(path)
    selected = {key.removeprefix('CONFIG_PACKAGE_'): value
                for key, value in actual.items()
                if key.startswith('CONFIG_PACKAGE_') and value in ('y', 'm')}
    unexpected = set(selected) - packages - ALLOWED_EXTRAS
    missing = {name for name in packages if selected.get(name) != 'y'}
    if unexpected or missing:
        raise ValueError('unsafe single-package config: '
                         f'outside allowlist={sorted(unexpected)}; missing y={sorted(missing)}')
    for name in ('ALL', 'ALL_KMODS', 'ALL_NONSHARED', 'BUILDBOT', 'SDK', 'IB', 'DEVELOPER'):
        if actual.get('CONFIG_' + name) in ('y', 'm'):
            raise ValueError(f'unsafe single-package config: CONFIG_{name} enabled')
    if actual.get('CONFIG_DEBUG') != 'y' or actual.get('CONFIG_USE_STRIP') != 'y':
        raise ValueError('diagnostic config lost DEBUG or GNU strip selection after defconfig')
    return actual


def configure_package_build(tree, config_text, package='procd'):
    config = tree / '.config'
    # First pass generates the full core package symbol inventory. No compilation.
    config.write_text(package_build_config(config_text, package=package))
    subprocess.run(['make', 'defconfig'], cwd=tree, check=True)
    symbols = re.findall(r'^\s*(?:menu)?config PACKAGE_([A-Za-z0-9_-]+)\s*$',
                         (tree / 'tmp/.config-package.in').read_text(), re.M)
    # Explicit n overrides "default y if DEFAULT_...". Removing a selection
    # does not: target defaults are regenerated by defconfig.
    config.write_text(package_build_config(config_text, symbols, package=package))
    subprocess.run(['make', 'defconfig'], cwd=tree, check=True)
    return check_package_build_config(config, package=package)


def compile_package_build(tree, package='procd'):
    # NO_DEPS bypasses the source-wide dependency union in subdir.mk. Therefore
    # invoke every required source in dependency order, in separate make runs.
    _, targets = build_plan(package)
    check_package_build_config(tree / '.config', package=package)
    for target in ('tools/install', 'toolchain/install'):
        subprocess.run(['make', '-j2', 'V=s', target], cwd=tree, check=True)
    for target in targets:
        check_package_build_config(tree / '.config', package=package)
        subprocess.run(['make', '-j2', 'V=s', 'NO_DEPS=1', 'DEVELOPER=', target],
                       cwd=tree, check=True)


def build(package):
    validate_package(package)
    out = ROOT / 'package-artifacts'
    out.mkdir(exist_ok=True)
    tree = ROOT / 'package-work'
    if tree.exists():
        raise ValueError('package-work already exists; use a clean checkout (no destructive reuse)')
    subprocess.run(['git', 'clone', '--filter=blob:none', '--no-checkout', '--single-branch', '-b', 'openwrt-24.10', 'https://github.com/immortalwrt/immortalwrt.git', str(tree)], check=True)
    subprocess.run(['git', 'checkout', '--detach', UPSTREAM], cwd=tree, check=True)
    check_sources(tree)
    # Core packages and the dependency closure are all in this pinned tree. No feed
    # update/install is needed. Capture any actual checkouts, never pretend these
    # are the unavailable feed SHAs of the running image.
    feeds = {p.name: run(['git', 'rev-parse', 'HEAD'], p) for p in (tree / 'feeds').glob('*') if p.is_dir() and (p / '.git').exists()}
    metadata = {'builder_commit': run(['git', 'rev-parse', 'HEAD'], ROOT), 'immortalwrt_commit': UPSTREAM,
                'installed_builder_reference': '9614a48ef63519596e6b6db411f4a274f9108ca6',
                'resolved_feeds': feeds,
                'feeds_policy': 'No feeds fetched/installed: package closure is in core. Original image feeds unavailable; not an original-image reproduction.',
                'baseline_sources': BASELINE, 'abi_config_required': ABI_CONFIG,
                'status': 'preparing'}
    if package == 'procd':
        metadata.update({'procd_source_commit': PROCD,
                         'diagnostic_changes': ['procd release 1.forensics1', 'CONFIG_DEBUG=y', 'GNU strip instead of sstrip for verifiable code segments',
                                                'backports: 89452657 trigger free on service delete, 2630deeb/a68677a6 non-string respawn/watchdog guards']})
    else:
        metadata.update({'uhttpd_source_commit': UHTTPD, 'uhttpd_package_version': UHTTPD_VERSION,
                         'diagnostic_changes': [f'uhttpd/uhttpd-mod-ubus source 2025-07-06 7e64e8ba -> 2026-11-05 93b05e0b (GHSA-788h-w5m4-j5xv and all uhttpd commits up to that tree)',
                                                'uhttpd release 2', 'CONFIG_DEBUG=y', 'GNU strip instead of sstrip for verifiable code segments']})
    (out / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    shutil.copy2(tree / 'feeds.conf.default', out / 'feeds.conf.unresolved-reference')
    if package == 'procd':
        apply_patch(tree)
    else:
        bump_uhttpd(tree)
    configure_package_build(tree, (ROOT / 'xgp.config').read_text(), package=package)
    shutil.copy2(tree / '.config', out / 'config.buildinfo')
    if package == 'procd':
        for patch in sorted((ROOT / 'patches/procd').glob('*.patch')):
            shutil.copy2(patch, out / patch.name)
    compile_package_build(tree, package=package)
    metadata['package_control'] = collect(tree, out, package=package)
    metadata['status'] = 'complete; target runtime not tested'
    (out / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')


def collect_image(tree, out):
    """Archive the code/symbol pair from THIS completed image build, never rebuild."""
    if run(['git', 'rev-parse', 'HEAD'], tree) != UPSTREAM:
        raise ValueError('image collection requires pinned upstream')
    check_sources(tree)
    config = check_config(tree / '.config')
    if config.get('CONFIG_DEBUG') != 'y' or config.get('CONFIG_USE_STRIP') != 'y':
        raise ValueError('image symbols require DEBUG and GNU strip')
    out.mkdir(parents=True, exist_ok=False)
    fields = collect(tree, out)
    feeds = {p.name: run(['git', 'rev-parse', 'HEAD'], p)
             for p in (tree / 'feeds').glob('*') if p.is_dir() and (p / '.git').exists()}
    metadata = {'builder_commit': run(['git', 'rev-parse', 'HEAD'], ROOT),
                'immortalwrt_commit': UPSTREAM, 'procd_source_commit': PROCD,
                'uhttpd_source_commit': UHTTPD,
                'resolved_feeds': feeds, 'package_control': fields,
                'status': 'collected from image build; target runtime not tested'}
    (out / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    shutil.copy2(tree / '.config', out / 'config.buildinfo')
    for patch in sorted((ROOT / 'patches/procd').glob('*.patch')):
        shutil.copy2(patch, out / patch.name)
    files = sorted(p for p in out.iterdir() if p.is_file())
    (out / 'sha256sums').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest() + '  ' + p.name + '\n' for p in files))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    patch = sub.add_parser('patch')
    patch.add_argument('tree', type=pathlib.Path)
    build_parser = sub.add_parser('build')
    build_parser.add_argument('--package', default='procd', choices=['procd', 'uhttpd'])
    image = sub.add_parser('collect-image')
    image.add_argument('tree', type=pathlib.Path)
    image.add_argument('output', type=pathlib.Path)
    args = parser.parse_args()
    if args.command == 'patch':
        apply_patch(args.tree.resolve())
    elif args.command == 'collect-image':
        collect_image(args.tree.resolve(), args.output.resolve())
    else:
        build(args.package)


if __name__ == '__main__':
    main()
