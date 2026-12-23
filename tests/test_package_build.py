import importlib.util
import io
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class PackageBuildTest(unittest.TestCase):
    def module(self):
        script = ROOT / 'scripts/package_forensics.py'
        self.assertTrue(script.is_file(), 'missing constrained package builder')
        spec = importlib.util.spec_from_file_location('package_forensics', script)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_allowlist_and_baseline_rejection(self):
        mod = self.module()
        with self.assertRaisesRegex(ValueError, 'allowlist'):
            mod.validate_package('procd; reboot')
        self.assertEqual(mod.validate_package('procd'), 'procd')
        self.assertEqual(mod.validate_package('uhttpd'), 'uhttpd')
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            with self.assertRaisesRegex(ValueError, 'baseline'):
                mod.check_sources(tmp)

    def test_source_and_config_guards(self):
        mod = self.module()
        mod.check_config(ROOT / 'xgp.config')
        with tempfile.TemporaryDirectory() as tmp:
            tree = pathlib.Path(tmp)
            # Explicit unit fixtures, NOT claims of a completed firmware build.
            for rel, values in mod.BASELINE.items():
                path = tree / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(''.join(f'{k}:={v}\n' for k, v in values.items()))
            jsonmk = tree / 'package/libs/libjson-c/Makefile'
            jsonmk.write_text(jsonmk.read_text() + 'ABI_VERSION:=5\n')
            mod.check_sources(tree)
            jsonmk.write_text(jsonmk.read_text().replace('ABI_VERSION:=5', 'ABI_VERSION:=6'))
            with self.assertRaisesRegex(ValueError, 'ABI must be 5'):
                mod.check_sources(tree)
            cfg = tree / '.config'
            cfg.write_text((ROOT / 'xgp.config').read_text().replace('CONFIG_GCC_VERSION="13.3.0"', 'CONFIG_GCC_VERSION="14.2.0"'))
            with self.assertRaisesRegex(ValueError, 'config ABI mismatch'):
                mod.check_config(cfg)

    def test_collect_real_elf_fixture_and_fail_closed(self):
        mod = self.module()
        def archive(entries):
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode='w:gz') as tar:
                for name, data in entries.items():
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
            return output.getvalue()
        with tempfile.TemporaryDirectory() as tmp:
            tree = pathlib.Path(tmp)
            out = tree / 'out'
            out.mkdir()
            with self.assertRaisesRegex(ValueError, 'exactly one procd IPK'):
                mod.collect(tree, out)
            source = tree / 'fixture.c'
            source.write_text('int main(void) { return 17; }\n')
            debug = tree / 'build_dir/target-fixture/procd-fixture/default/ipkg-install/usr/sbin/procd'
            debug.parent.mkdir(parents=True)
            subprocess.run(['aarch64-linux-gnu-gcc', '-g3', '-fPIE', '-pie', str(source), '-o', str(debug)], check=True)
            stripped = tree / 'stripped'
            subprocess.run(['aarch64-linux-gnu-strip', '--strip-all', '-o', str(stripped), str(debug)], check=True)
            readelf = tree / 'staging_dir/toolchain-fixture/bin/aarch64-openwrt-linux-musl-readelf'
            readelf.parent.mkdir(parents=True)
            readelf.symlink_to(shutil.which('aarch64-linux-gnu-readelf'))
            control = b'Package: procd\nArchitecture: aarch64_generic\nVersion: 2024.12.22~42d39376-r1.forensics1\nDepends: libc, libubox20240329, libubus20250102, libudebug, libjson-c5\n'
            ipk = tree / 'bin/packages/fixture/procd_fixture.ipk'
            ipk.parent.mkdir(parents=True)
            def write_ipk(binary, ctl=control):
                ipk.write_bytes(archive({'control.tar.gz': archive({'./control': ctl}), 'data.tar.gz': archive({'./sbin/procd': binary})}))
            write_ipk(stripped.read_bytes())
            mod.collect(tree, out)
            self.assertTrue((out / 'procd.unstripped').is_file())
            # Exercise the full-image collector against the same real ELF pair.
            # Source manifests below are explicit unit fixtures, not a firmware build.
            for rel, values in mod.BASELINE.items():
                path = tree / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(''.join(f'{k}:={v}\n' for k, v in values.items()))
            jsonmk = tree / 'package/libs/libjson-c/Makefile'
            jsonmk.write_text(jsonmk.read_text() + 'ABI_VERSION:=5\n')
            (tree / '.config').write_bytes((ROOT / 'xgp.config').read_bytes())
            subprocess.run(['git', 'init', '-q', str(tree)], check=True)
            subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                            '-c', 'core.hooksPath=/dev/null', 'commit', '-q', '--allow-empty', '-m', 'unit fixture'], cwd=tree, check=True)
            setattr(mod, 'UPSTREAM', mod.run(['git', 'rev-parse', 'HEAD'], tree))
            image_out = tree / 'image-evidence'
            mod.collect_image(tree, image_out)
            self.assertIn('procd.unstripped', (image_out / 'sha256sums').read_text())
            self.assertTrue((image_out / 'metadata.json').is_file())
            with self.assertRaises(FileExistsError):
                mod.collect_image(tree, image_out)
            # A new executable can never be paired with the old symbols.
            source.write_text('int main(void) { return 18; }\n')
            subprocess.run(['aarch64-linux-gnu-gcc', '-fPIE', '-pie', str(source), '-o', str(stripped)], check=True)
            write_ipk(stripped.read_bytes())
            with self.assertRaisesRegex(ValueError, 'DO NOT MATCH'):
                mod.collect(tree, out)
            write_ipk(debug.read_bytes(), control.replace(b'libubus20250102', b'libubus20220601'))
            with self.assertRaisesRegex(ValueError, 'dependency ABI missing'):
                mod.collect(tree, out)
            # A matching binary without DWARF is also rejected.
            subprocess.run(['aarch64-linux-gnu-strip', '--strip-debug', str(debug)], check=True)
            write_ipk(debug.read_bytes())
            with self.assertRaisesRegex(ValueError, 'missing DWARF'):
                mod.collect(tree, out)

    def test_uhttpd_bump_and_collect(self):
        mod = self.module()
        def archive(entries):
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode='w:gz') as tar:
                for name, data in entries.items():
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
            return output.getvalue()
        with tempfile.TemporaryDirectory() as tmp:
            tree = pathlib.Path(tmp)
            # Baseline sources + uhttpd Makefile fixture, then a real git commit.
            for rel, values in mod.BASELINE.items():
                path = tree / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(''.join(f'{k}:={v}\n' for k, v in values.items()))
            jsonmk = tree / 'package/libs/libjson-c/Makefile'
            jsonmk.write_text(jsonmk.read_text() + 'ABI_VERSION:=5\n')
            umk = tree / 'package/network/services/uhttpd/Makefile'
            umk.parent.mkdir(parents=True)
            umk.write_text(''.join(f'{k}:={v}\n' for k, v in mod.UHTTPD_BASELINE.items()))
            subprocess.run(['git', 'init', '-q', str(tree)], check=True)
            subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                            '-c', 'core.hooksPath=/dev/null', 'commit', '-q', '--allow-empty', '-m', 'unit fixture'], cwd=tree, check=True)
            setattr(mod, 'UPSTREAM', mod.run(['git', 'rev-parse', 'HEAD'], tree))
            mod.bump_uhttpd(tree)
            self.assertEqual(mod.assignments(umk), mod.UHTTPD_FIXED)
            with self.assertRaisesRegex(ValueError, 'baseline mismatch: uhttpd'):
                mod.bump_uhttpd(tree)
            # Collect the two uhttpd IPKs with real ELF pairs.
            out = tree / 'out'
            out.mkdir()
            readelf = tree / 'staging_dir/toolchain-fixture/bin/aarch64-openwrt-linux-musl-readelf'
            readelf.parent.mkdir(parents=True)
            readelf.symlink_to(shutil.which('aarch64-linux-gnu-readelf'))
            def make_binary(tag, value, rel):
                source = tree / f'fixture-{tag}.c'
                source.write_text(f'int main(void) {{ return {value}; }}\n')
                debug = tree / f'build_dir/target-fixture/uhttpd-2026.11.05~93b05e0b/ipkg-install/{rel}'
                debug.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(['aarch64-linux-gnu-gcc', '-g3', '-fPIE', '-pie', str(source), '-o', str(debug)], check=True)
                stripped = tree / f'stripped-{tag}'
                subprocess.run(['aarch64-linux-gnu-strip', '--strip-all', '-o', str(stripped), str(debug)], check=True)
                return stripped.read_bytes()
            uhttpd_bin = make_binary('uhttpd', 17, 'usr/sbin/uhttpd')
            ubus_bin = make_binary('ubus', 18, 'usr/lib/uhttpd_ubus.so')
            def control(pkg, deps):
                return (f'Package: {pkg}\nArchitecture: aarch64_generic\nVersion: {mod.UHTTPD_VERSION}\nDepends: {deps}\n').encode()
            def write_ipk(path, ctl, member, binary):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(archive({'control.tar.gz': archive({'./control': ctl}),
                                          'data.tar.gz': archive({f'./{member}': binary})}))
            write_ipk(tree / 'bin/packages/fixture/uhttpd_2026.11.05~93b05e0b-r2_aarch64_generic.ipk',
                      control('uhttpd', 'libc, libubox20240329, libblobmsg-json20240329, libjson-script20240329, libjson-c5'),
                      'usr/sbin/uhttpd', uhttpd_bin)
            mod_ipk = tree / 'bin/packages/fixture/uhttpd-mod-ubus_2026.11.05~93b05e0b-r2_aarch64_generic.ipk'
            write_ipk(mod_ipk, control('uhttpd-mod-ubus', 'uhttpd, libubus20250102, libblobmsg-json20240329'),
                      'usr/lib/uhttpd_ubus.so', ubus_bin)
            fields = mod.collect_uhttpd(tree, out)
            self.assertEqual(fields['uhttpd']['Package'], 'uhttpd')
            self.assertTrue((out / 'uhttpd_ubus.so.unstripped').is_file())
            self.assertTrue((out / 'uhttpd-control.txt').is_file())
            # Missing mod-ubus IPK fails closed.
            mod_ipk.unlink()
            with self.assertRaisesRegex(ValueError, 'uhttpd-mod-ubus IPK'):
                mod.collect_uhttpd(tree, out)

    def test_uhttpd_build_plan(self):
        mod = self.module()
        packages, targets = mod.build_plan('uhttpd')
        self.assertIn('uhttpd', packages)
        self.assertIn('uhttpd-mod-ubus', packages)
        self.assertIn('libustream-openssl', packages)
        self.assertIn('package/network/services/uhttpd/compile', targets)
        self.assertIn('package/libs/ustream-ssl/compile', targets)
        self.assertEqual(targets.index('package/libs/openssl/compile'),
                         targets.index('package/libs/ustream-ssl/compile') - 1)
        self.assertNotIn('package/system/procd/compile', targets)
        config = mod.package_build_config((ROOT / 'xgp.config').read_text(), package='uhttpd')
        self.assertIn('CONFIG_PACKAGE_uhttpd=y', config)
        self.assertIn('CONFIG_PACKAGE_uhttpd-mod-ubus=y', config)
        self.assertNotIn('CONFIG_PACKAGE_uhttpd-mod-lua', config)

    def test_full_image_exports_matching_symbols(self):
        mod = self.module()
        config = mod.assignments(ROOT / 'xgp.config')
        self.assertEqual(config.get('CONFIG_DEBUG'), 'y')
        self.assertEqual(config.get('CONFIG_USE_STRIP'), 'y')
        text = (ROOT / '.github/workflows/build.yml').read_text()
        self.assertEqual(text.count('package_forensics.py collect-image'), 2)
        self.assertIn('procd-forensics-base.tar.gz', text)
        self.assertIn('procd-forensics-istore.tar.gz', text)

    def test_workflow_manual_only_and_no_release(self):
        workflow = ROOT / '.github/workflows/build-package.yml'
        self.assertTrue(workflow.is_file(), 'missing manual package workflow')
        text = workflow.read_text()
        self.assertIn('workflow_dispatch:', text)
        self.assertIn('libc6-dev-arm64-cross', text)
        self.assertNotIn('schedule:', text)
        self.assertNotIn('contents: write', text)
        self.assertNotIn('action-gh-release', text)
        self.assertIn('if: always()', text)
        self.assertIn('if-no-files-found: error', text)


if __name__ == '__main__':
    unittest.main()
