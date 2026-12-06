# XGP diagnostic procd installation

This script is pinned to release `v0.261201.182427`, base IPK SHA256 `e30cd6ff27ecc8872f56dd6439013e281ce9736128bc9f814d9e3ebad718e585`. It does not flash a firmware image, update package indexes, reboot, enable core dumping, or launch a second procd.

On the XGP host (not in Docker), as root:

```sh
S=/mnt/ssd0/hermes_arm64/workspace/tinker/03-code/xgp-procd-forensics/scripts/install-procd-forensics.sh
sh "$S" check
# Only when check passes AND a usable recovery path is arranged:
sh "$S" install --recovery-ready
# Only when INSTALL PASS is printed and you accept loss of remote access:
reboot
# After the router comes back:
sh "$S" verify
```

`check` checks host PID1, board identity, architecture, SSD device identity, known dependency versions, downloaded IPK SHA256 and an opkg noaction run. It writes a working directory and log on SSD, but does not install a package. If downloading fails, place the exact released IPK at `/mnt/ssd0/hermes_arm64/procd-install-261201182427/procd-forensics-base.ipk` then retry; SHA256 is still mandatory. Do not disable TLS validation or force dependencies/signatures.

`install` requires `--recovery-ready`, backs up all existing procd package files (excluding directories to prevent recursive root backups), installed package list and opkg status. It then creates `logs/procd-crash.log` without truncating old contents, installs the fixed IPK and verifies the disk binary hash. No service restart is needed or appropriate: old PID1 remains loaded until a full reboot. A failed install or post-install hash check means DO NOT REBOOT; inspect the printed backup/install.log. No automatic destructive rollback is attempted.

`verify` hashes `/proc/1/exe` and `/sbin/procd`, compares installed package version and checks the SSD crash log. Before a reboot, it should fail if PID1 is still the old binary. It does not induce a crash. Success proves deployment, not real fault persistence.

Backups are in `/mnt/ssd0/hermes_arm64/procd-install-261201182427/backup-*`. They are file-level evidence, not an original signed IPK or a tested boot recovery system. Keep the old firmware image and a working console/failsafe recovery method; file restoration also needs package-state reconciliation and may require offline overlay access. Never assume Hermes remains reachable if PID1 cannot boot.

Default: register/maps dump only. Core dumping is deliberately not enabled here: PID1 default fatal-signal/panic/watchdog behavior is not tested, and changing it is a separate high-risk experiment. The script refuses an existing `procd-core-enable` marker.

Do NOT run the new `/sbin/procd` as an ordinary daemon for a smoke test: skipping PID1 signal setup does not make the rest of the program read-only or harmless. Do not rely on an `/overlay/upper` pathname (layout can differ); deployed executable hashes are the acceptance check.

Offline tests: `python3 -m unittest discover -s tests -v`. Installer tests exercise CLI rejection, bad/real release checksum, mocked dependency/dry-run failures and stale-PID1 rejection. The real opkg install, BusyBox host execution, restart and real crash persistence have NOT been executed by the agent.
