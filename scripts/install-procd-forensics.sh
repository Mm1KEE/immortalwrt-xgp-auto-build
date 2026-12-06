#!/bin/sh
# XGP only. Pinned release, no auto-reboot, no core enable, no second procd.
set -eu
PATH='/usr/sbin:/usr/bin:/sbin:/bin'
export PATH
LC_ALL=C
export LC_ALL
umask 077
VERSION='2024.12.22~42d39376-r1.forensics1'
IPK_SHA='2da0805a2c5d494a5e26ca6a28c3ba25bb714b79253b280daf17b72b13542111'
EXE_SHA='a66a7058639f2fb3c0b935836f6a1e47fb896c0ed82e9f6adf6786a015f4cce2'
# Single-package build of 2026-12-06 (run 47660262004), copied onto the SSD share.
IPK_FILE='/mnt/ssd0/hermes_arm64/workspace/tinker/02-data/procd-pkg-47660262004/procd_2024.12.22~42d39376-r1.forensics1_aarch64_generic.ipk'
LOGDIR='/mnt/ssd0/hermes_arm64/logs'
WORK='/mnt/ssd0/hermes_arm64/procd-install-261206'
IPK="$WORK/procd-forensics-base.ipk"
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
check_hash() {
    actual=$(sha256sum "$1") || fail "SHA256 read failed: $1"
    actual=${actual%% *}
    [ "$actual" = "$2" ] || fail "SHA256 mismatch: $1"
}
usage() {
    printf '%s\n' 'XGP procd installer (fixed release v0.261201.182427)' \
      '  sh install-procd-forensics.sh check' \
      '  sh install-procd-forensics.sh install --recovery-ready' \
      '  sh install-procd-forensics.sh verify' \
      'check: validate platform/dependencies, download+hash IPK, opkg dry run.' \
      'install: backup complete installed procd package, prepare log, install; NEVER reboot.' \
      '--recovery-ready: you have a working recovery console/firmware and accept PID1 boot risk.' \
      'verify: after MANUAL reboot, hash running /proc/1/exe and on-disk procd.'
}
platform() {
    [ "$(id -u)" = 0 ] || fail 'Run as root on the XGP HOST, not inside Docker.'
    for cmd in opkg sha256sum stat tar awk df readlink; do
        command -v "$cmd" >/dev/null 2>&1 || fail "Missing command: $cmd"
    done
    [ "$(cat /proc/1/comm)" = procd ] || fail 'PID1 is not procd; wrong machine/container.'
    [ "$(uname -m)" = aarch64 ] || fail 'Not aarch64.'
    [ -f /tmp/sysinfo/board_name ] || fail 'Missing OpenWrt board identity.'
    [ "$(cat /tmp/sysinfo/board_name)" = 'nlnet,xiguapi-v3' ] || fail 'Not XGPv3; stop.'
    for p in /mnt/ssd0 /mnt/ssd0/hermes_arm64 "$LOGDIR"; do
        [ -d "$p" ] && [ ! -L "$p" ] || fail "Missing or symlink directory: $p"
    done
    [ "$(stat -c %d /mnt/ssd0)" != "$(stat -c %d /mnt)" ] || fail 'SSD is not separately mounted.'
    [ "$(stat -c %d "$LOGDIR")" = "$(stat -c %d /mnt/ssd0)" ] || fail 'Log directory not on SSD.'
    [ ! -e "$LOGDIR/procd-core-enable" ] && [ ! -L "$LOGDIR/procd-core-enable" ] || fail 'Core marker exists; this installer only supports default register logging.'
}
installed_version() {
    opkg list-installed "$1" | awk -v p="$1" '$1==p {print $3}'
}
dependencies() {
    # Exact known baseline. A mismatch means STOP, not --force-depends.
    for spec in \
      'libubox20240329=2025.07.23~49056d17-r1' \
      'libubus20250102=2025.10.17~60e04048-r1' \
      'libjson-c5=0.18-r1' \
      'libjson-script20240329=2025.07.23~49056d17-r1' \
      'libblobmsg-json20240329=2025.07.23~49056d17-r1' \
      'ubus=2025.10.17~60e04048-r1' \
      'ubusd=2025.10.17~60e04048-r1' \
      'jshn=2025.07.23~49056d17-r1' \
      'libudebug=2025.08.24~edeb4d6d'; do
        name=${spec%%=*}; want=${spec#*=}; got=$(installed_version "$name")
        [ "$got" = "$want" ] || fail "Dependency $name: installed=$got expected=$want"
    done
    for name in libc ubox; do
        [ -n "$(installed_version "$name")" ] || fail "Missing dependency: $name"
    done
    got=$(installed_version procd)
    case "$got" in '2024.12.22~42d39376-r1'|"$VERSION") ;; *) fail "Unexpected installed procd: $got";; esac
}
prepare_work() {
    [ ! -L "$WORK" ] || fail 'Work directory is a symlink.'
    mkdir -p "$WORK"
    [ "$(stat -c %u "$WORK")" = 0 ] || fail 'Work directory not owned by root.'
    chmod 700 "$WORK"
    [ "$(df -Pk "$WORK" | awk 'END {print $4}')" -ge 32768 ] || fail 'Need at least 32 MiB SSD space.'
}
fetch() {
    [ ! -L "$IPK" ] || fail 'Work IPK is a symlink.'
    if [ ! -f "$IPK" ]; then
        [ -f "$IPK_FILE" ] || fail "IPK missing: expected $IPK_FILE"
        tmp=$(mktemp "$WORK/copy.XXXXXX") || fail 'mktemp failed'
        cp "$IPK_FILE" "$tmp" || { rm -f "$tmp"; fail 'Copy failed'; }
        check_hash "$tmp" "$IPK_SHA"
        mv "$tmp" "$IPK"
    fi
    check_hash "$IPK" "$IPK_SHA"
}
check() {
    platform; dependencies; prepare_work; fetch
    opkg --noaction install "$IPK" > "$WORK/opkg-dry-run.log" 2>&1 || { cat "$WORK/opkg-dry-run.log"; fail 'opkg dry run failed; do not bypass dependency/signature checks.'; }
    cat "$WORK/opkg-dry-run.log"
    printf 'CHECK PASS. IPK: %s\nNo package installed; no reboot.\n' "$IPK"
}
install() {
    [ "${1:-}" = '--recovery-ready' ] || fail 'First arrange recovery access; then use install --recovery-ready.'
    check
    mkdir /var/lock/procd-forensics-install.lock 2>/dev/null || fail 'Another installer/leftover lock exists: /var/lock/procd-forensics-install.lock'
    trap 'rmdir /var/lock/procd-forensics-install.lock' EXIT
    trap 'exit 1' HUP INT TERM
    current=$(sha256sum /sbin/procd | cut -d' ' -f1)
    if [ "$(installed_version procd)" = "$VERSION" ] && [ "$current" = "$EXE_SHA" ]; then
        printf 'This build is already installed; run verify after a manual reboot.\n'; return
    fi
    backup="$WORK/backup-$(date +%Y%m%d-%H%M%S)"
    mkdir "$backup"
    opkg list-installed > "$backup/installed-packages.txt"
    opkg status procd > "$backup/procd-status.txt"
    opkg files procd > "$backup/procd-files.txt"
    # Preserve all existing files in the package, not just /sbin/procd.
    : > "$backup/paths.txt"
    while IFS= read -r path; do
        case "$path" in /*) ;; *) continue;; esac
        case "$path" in *'/../'*|*'/./'*|*' '*|*'\t'*) fail 'Unexpected package path';; esac
        # Never archive directories recursively: opkg may list / or /etc.
        if [ -f "$path" ] || [ -L "$path" ]; then
            printf '%s\n' "${path#/}" >> "$backup/paths.txt"
        fi
    done < "$backup/procd-files.txt"
    [ -s "$backup/paths.txt" ] || fail 'Cannot obtain package file list.'
    tar -czf "$backup/procd-files-before.tar.gz" -C / -T "$backup/paths.txt"
    tar -tzf "$backup/procd-files-before.tar.gz" > "$backup/archive-list.txt"
    cp -p /sbin/procd "$backup/procd.before"
    sha256sum "$backup/procd.before" > "$backup/procd.before.sha256"
    cp -p /usr/lib/opkg/status "$backup/opkg-status.before"
    printf 'File backup: %s\nNot a complete boot recovery or original signed IPK.\n' "$backup"
    logfile="$LOGDIR/procd-crash.log"
    [ ! -L "$logfile" ] || fail 'Log file is a symlink.'
    [ ! -e "$logfile" ] || [ -f "$logfile" ] || fail 'Log path is not a regular file.'
    touch "$logfile"; chown 0:0 "$logfile"; chmod 644 "$logfile"
    # Same package version but different bytes: force a reinstall so the new
    # binary replaces the earlier diagnostic build.
    if [ "$(installed_version procd)" = "$VERSION" ]; then
        opkg install --force-reinstall "$IPK" > "$backup/install.log" 2>&1 || { cat "$backup/install.log"; fail 'Install failed; do not reboot. Inspect package/backup state.'; }
    else
        opkg install "$IPK" > "$backup/install.log" 2>&1 || { cat "$backup/install.log"; fail 'Install failed; do not reboot. Inspect package/backup state.'; }
    fi
    cat "$backup/install.log"
    check_hash /sbin/procd "$EXE_SHA"
    [ "$(installed_version procd)" = "$VERSION" ] || fail 'Installed version readback failed; DO NOT REBOOT.'
    sync
    printf 'INSTALL PASS. Old PID1 is STILL RUNNING. No reboot performed.\nWhen recovery is ready, manually reboot the host, then run: sh %s verify\n' "$0"
}
verify() {
    platform
    [ "$(installed_version procd)" = "$VERSION" ] || fail 'Package version does not match.'
    check_hash /sbin/procd "$EXE_SHA"
    check_hash /proc/1/exe "$EXE_SHA"
    [ -f "$LOGDIR/procd-crash.log" ] && [ ! -L "$LOGDIR/procd-crash.log" ] || fail 'Crash logfile missing or symlink.'
    [ "$(stat -c %d "$LOGDIR/procd-crash.log")" = "$(stat -c %d /mnt/ssd0)" ] || fail 'Crash file not on SSD.'
    printf 'VERIFY PASS: package, disk binary and RUNNING PID1 match.\nRegister/maps logging prepared. Real crash persistence remains untested.\n'
}
# dispatch
case "${1:---help}" in
    --help|help) usage;;
    check) [ "$#" = 1 ] || fail 'Unexpected arguments'; check;;
    install) [ "$#" = 2 ] || fail 'Use install --recovery-ready'; install "$2";;
    verify) [ "$#" = 1 ] || fail 'Unexpected arguments'; verify;;
    *) usage; exit 2;;
esac
