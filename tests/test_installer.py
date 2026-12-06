import pathlib, subprocess, tempfile, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/install-procd-forensics.sh'

class InstallerTest(unittest.TestCase):
    def test_cli_and_guard(self):
        self.assertTrue(SCRIPT.is_file(), 'installer missing')
        r = subprocess.run(['sh', str(SCRIPT), '--help'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run(['sh', str(SCRIPT), 'reboot'], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)

    def test_hash_fail_closed(self):
        self.assertTrue(SCRIPT.is_file(), 'installer missing')
        definitions = SCRIPT.read_text().split('# dispatch')[0]
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / 'bad.ipk'; p.write_bytes(b'wrong package')
            r = subprocess.run(['sh', '-c', definitions + '\ncheck_hash "$1" "$IPK_SHA"\n', 'test', str(p)], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('SHA256', r.stderr)

    def test_real_release_hash(self):
        self.assertTrue(SCRIPT.is_file(), 'installer missing')
        p = pathlib.Path('/opt/data/workspace/tinker/02-data/procd-pkg-47660262004/procd_2024.12.22~42d39376-r1.forensics1_aarch64_generic.ipk')
        if not p.exists(): self.skipTest('release fixture unavailable')
        definitions = SCRIPT.read_text().split('# dispatch')[0]
        r = subprocess.run(['sh', '-c', definitions + '\ncheck_hash "$1" "$IPK_SHA"\n', 'test', str(p)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_dependency_mismatch_blocks(self):
        definitions = SCRIPT.read_text().split('# dispatch')[0]
        r = subprocess.run(['sh', '-c', definitions + '\ninstalled_version() { echo wrong; }; dependencies\n'], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('Dependency libubox', r.stderr)

    def test_dry_run_failure_blocks(self):
        definitions = SCRIPT.read_text().split('# dispatch')[0]
        with tempfile.TemporaryDirectory() as d:
            shell = definitions + '\nWORK="$1"; platform() { :; }; dependencies() { :; }; prepare_work() { :; }; fetch() { :; }; opkg() { echo rejected; return 1; }; check\n'
            r = subprocess.run(['sh', '-c', shell, 'test', d], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('dry run failed', r.stderr)

    def test_running_pid1_checked(self):
        definitions = SCRIPT.read_text().split('# dispatch')[0]
        shell = definitions + '\nplatform() { :; }; installed_version() { echo "$VERSION"; }; check_hash() { case "$1" in /proc/1/exe) fail "OLD PID1";; esac; }; verify\n'
        r = subprocess.run(['sh', '-c', shell], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('OLD PID1', r.stderr)

if __name__ == '__main__': unittest.main()
