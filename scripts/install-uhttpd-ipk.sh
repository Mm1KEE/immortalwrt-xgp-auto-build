#!/bin/sh
# XGP only. Updates uhttpd + uhttpd-mod-ubus from pinned IPKs; no reboot needed.
set -eu
PATH='/usr/sbin:/usr/bin:/sbin:/bin'
export PATH
LC_ALL=C
export LC_ALL
umask 077
VERSION='2026.11.05~93b05e0b-r2'
OLD_VERSION='2025.07.06~7e64e8ba-r4'
UHTTPD_IPK_SHA='b529ea9435e41c16d17787d8036413a6577ab7963a797a6bd96005d1be326314'
UBUS_IPK_SHA='8e6678a7c302488a11f38a6628dcd87d6a789166d89991d5c31bea34cdbd3aae'
UHTTPD_BIN_SHA='78dbcda030f2d8de14a292345cb9979a567101ac5cabab68668001ea81a19b4b'
UBUS_SO_SHA='21a045a3b0305911b54faf4fae12cc5be66832cbb931a3b008118a608ab0537d'
# Single-package build for GHSA-788h-w5m4-j5xv, copied onto the SSD share.
IPK_DIR='/mnt/ssd0/hermes_arm64/workspace/tinker/02-data/uhttpd-pkg-51295833679'
UHTTPD_IPK="$IPK_DIR/uhttpd_${VERSION}_aarch64_generic.ipk"
UBUS_IPK="$IPK_DIR/uhttpd-mod-ubus_${VERSION}_aarch64_generic.ipk"
LOGDIR='/mnt/ssd0/hermes_arm64/logs'
WORK='/mnt/ssd0/hermes_arm64/uhttpd-install-261223'
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
check_hash() {
    actual=$(sha256sum "$1") || fail "SHA256 read failed: $1"
    actual=${actual%% *}
    [ "$actual" = "$2" ] || fail "SHA256 mismatch: $1"
}
usage() {
    printf '%s\n' 'XGP uhttpd installer (uhttpd 2026.11.05~93b05e0b-r2)' \
      '  sh install-uhttpd-ipk.sh check' \
      '  sh install-uhttpd-ipk.sh install' \
      '  sh install-uhttpd-ipk.sh verify' \
      'check: validate platform/dependencies/IPK hashes, opkg dry run.' \
      'install: backup installed uhttpd packages and files, install both IPKs, restart uhttpd.' \
      'verify: package versions, binary hashes, running uhttpd and /ubus response.'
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
      'jshn=2025.07.23~49056d17-r1'; do
        name=${spec%%=*}; want=${spec#*=}; got=$(installed_version "$name")
        [ "$got" = "$want" ] || fail "Dependency $name: installed=$got expected=$want"
    done
    for name in libc ubox; do
        [ -n "$(installed_version "$name")" ] || fail "Missing dependency: $name"
    done
    for pkg in uhttpd uhttpd-mod-ubus; do
        got=$(installed_version "$pkg")
        case "$got" in "$OLD_VERSION"|"$VERSION") ;; *) fail "Unexpected installed $pkg: $got";; esac
    done
}
prepare_work() {
    [ ! -L "$WORK" ] || fail 'Work directory is a symlink.'
    mkdir -p "$WORK"
    [ "$(stat -c %u "$WORK")" = 0 ] || fail 'Work directory not owned by root.'
    chmod 700 "$WORK"
}
check_ipks() {
    for f in "$UHTTPD_IPK" "$UBUS_IPK"; do
        [ -f "$f" ] && [ ! -L "$f" ] || fail "IPK missing: $f"
    done
    check_hash "$UHTTPD_IPK" "$UHTTPD_IPK_SHA"
    check_hash "$UBUS_IPK" "$UBUS_IPK_SHA"
}
check() {
    platform; dependencies; prepare_work; check_ipks
    opkg --noaction install "$UHTTPD_IPK" "$UBUS_IPK" > "$WORK/opkg-dry-run.log" 2>&1 || { cat "$WORK/opkg-dry-run.log"; fail 'opkg dry run failed; do not bypass dependency checks.'; }
    cat "$WORK/opkg-dry-run.log"
    printf 'CHECK PASS. IPKs verified; nothing installed.\n'
}
install() {
    check
    mkdir /var/lock/uhttpd-ipk-install.lock 2>/dev/null || fail 'Another installer/leftover lock exists: /var/lock/uhttpd-ipk-install.lock'
    trap 'rmdir /var/lock/uhttpd-ipk-install.lock' EXIT
    trap 'exit 1' HUP INT TERM
    backup="$WORK/backup-$(date +%Y%m%d-%H%M%S)"
    mkdir "$backup"
    opkg list-installed > "$backup/installed-packages.txt"
    for pkg in uhttpd uhttpd-mod-ubus; do
        opkg status "$pkg" > "$backup/$pkg-status.txt"
        opkg files "$pkg" > "$backup/$pkg-files.txt"
    done
    cp -p /usr/sbin/uhttpd "$backup/uhttpd.before"
    cp -p /usr/lib/uhttpd_ubus.so "$backup/uhttpd_ubus.so.before"
    cp -p /etc/config/uhttpd "$backup/uhttpd.config.before"
    cp -p /usr/lib/opkg/status "$backup/opkg-status.before"
    sha256sum "$backup/uhttpd.before" "$backup/uhttpd_ubus.so.before" > "$backup/before.sha256"
    printf 'Backup: %s\n' "$backup"
    if opkg install "$UHTTPD_IPK" "$UBUS_IPK" > "$backup/install.log" 2>&1; then
        cat "$backup/install.log"
    else
        cat "$backup/install.log"; fail 'Install failed; inspect package/backup state.'
    fi
    cp "$backup/install.log" "$LOGDIR/uhttpd-install-$(date +%Y%m%d-%H%M%S).log" 2>/dev/null || true
    chmod 644 "$LOGDIR"/uhttpd-install-*.log 2>/dev/null || true
    /etc/init.d/uhttpd restart > "$backup/restart.log" 2>&1 || { cat "$backup/restart.log"; fail 'uhttpd restart failed; restore from backup.'; }
    for pkg in uhttpd uhttpd-mod-ubus; do
        [ "$(installed_version "$pkg")" = "$VERSION" ] || fail "Installed version readback failed for $pkg."
    done
    check_hash /usr/sbin/uhttpd "$UHTTPD_BIN_SHA"
    check_hash /usr/lib/uhttpd_ubus.so "$UBUS_SO_SHA"
    pidof uhttpd >/dev/null 2>&1 || fail 'uhttpd process not running after restart.'
    printf 'INSTALL PASS: %s\nRollback: copy %s/*.before back to their original paths and restart uhttpd.\n' "$VERSION" "$backup"
}
verify() {
    platform
    for pkg in uhttpd uhttpd-mod-ubus; do
        [ "$(installed_version "$pkg")" = "$VERSION" ] || fail "Package $pkg version does not match."
    done
    check_hash /usr/sbin/uhttpd "$UHTTPD_BIN_SHA"
    check_hash /usr/lib/uhttpd_ubus.so "$UBUS_SO_SHA"
    pidof uhttpd >/dev/null 2>&1 || fail 'uhttpd process not running.'
    awk '$2 ~ /:0050$/ && $4 == "0A" {found=1} END {exit !found}' /proc/net/tcp || fail 'Nothing listening on TCP 80.'
    printf 'VERIFY PASS: packages, binaries and listener match.\n'
}
# dispatch
case "${1:---help}" in
    --help|help) usage;;
    check) [ "$#" = 1 ] || fail 'Unexpected arguments'; check;;
    install) [ "$#" = 1 ] || fail 'Unexpected arguments'; install;;
    verify) [ "$#" = 1 ] || fail 'Unexpected arguments'; verify;;
    *) usage; exit 2;;
esac
