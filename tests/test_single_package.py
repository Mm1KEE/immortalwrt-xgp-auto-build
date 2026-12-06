"""Offline guards and GNU make behavior using the pinned upstream subdir.mk."""
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_package_build

ROOT = pathlib.Path(__file__).resolve().parents[1]


class SinglePackageTest(unittest.TestCase):
    def setUp(self):
        self.mod = test_package_build.PackageBuildTest().module()

    def config(self):
        return self.mod.package_build_config((ROOT / 'xgp.config').read_text(),
                                             self.mod.BUILD_PACKAGES | {'kmod-gpio-button-hotplug', 'busybox'})

    def test_explicit_negation_preserves_abi(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / '.config'
            path.write_text(self.config())
            self.mod.check_package_build_config(path)
            text = path.read_text()
            self.assertIn('# CONFIG_PACKAGE_kmod-gpio-button-hotplug is not set', text)
            self.assertIn('# CONFIG_PACKAGE_busybox is not set', text)
            self.assertNotIn('CONFIG_DEFAULT_', text)
            self.assertNotIn('CONFIG_FEED_', text)
            self.assertNotIn('CONFIG_PACKAGE_luci=y', text)

    def test_selected_modules_and_unrelated_packages_fail_closed(self):
        for symbol in ('kmod-gpio-button-hotplug', 'kmod_new', 'ncurses', 'busybox', 'procd-selinux'):
            for value in ('y', 'm'):
                with self.subTest(symbol=symbol, value=value), tempfile.TemporaryDirectory() as tmp:
                    path = pathlib.Path(tmp) / '.config'
                    path.write_text(self.config() + f'CONFIG_PACKAGE_{symbol}={value}\n')
                    with self.assertRaises(ValueError):
                        self.mod.check_package_build_config(path)

    def test_missing_dependencies_diagnostics_and_bulk_modes_fail_closed(self):
        changes = [('CONFIG_PACKAGE_libuci=y', '# CONFIG_PACKAGE_libuci is not set'),
                   ('CONFIG_PACKAGE_procd=y', 'CONFIG_PACKAGE_procd=m'),
                   ('CONFIG_DEBUG=y', '# CONFIG_DEBUG is not set'),
                   ('CONFIG_USE_STRIP=y', '# CONFIG_USE_STRIP is not set')]
        changes += [(f'# CONFIG_{name} is not set', f'CONFIG_{name}=y') for name in
                    ('ALL', 'ALL_KMODS', 'ALL_NONSHARED', 'BUILDBOT', 'SDK', 'IB', 'DEVELOPER')]
        for old, new in changes:
            with self.subTest(new=new), tempfile.TemporaryDirectory() as tmp:
                path = pathlib.Path(tmp) / '.config'
                path.write_text(self.config().replace(old, new))
                with self.assertRaises(ValueError):
                    self.mod.check_package_build_config(path)

    def test_metadata_inventory_and_second_defconfig(self):
        with self.assertRaisesRegex(ValueError, 'metadata missing'):
            self.mod.package_build_config('', {'procd'})
        with tempfile.TemporaryDirectory() as tmp:
            tree = pathlib.Path(tmp)
            (tree / 'tmp').mkdir()
            symbols = self.mod.BUILD_PACKAGES | {'kmod-gpio-button-hotplug', 'busybox'}
            (tree / 'tmp/.config-package.in').write_text(''.join(f'config PACKAGE_{s}\n' for s in symbols))
            configs = []
            def defconfig(args, **kwargs):
                self.assertEqual(args, ['make', 'defconfig'])
                configs.append((tree / '.config').read_text())
            with patch.object(self.mod.subprocess, 'run', side_effect=defconfig):
                self.mod.configure_package_build(tree, (ROOT / 'xgp.config').read_text())
            self.assertEqual(len(configs), 2)
            self.assertNotIn('# CONFIG_PACKAGE_busybox is not set', configs[0])
            self.assertIn('# CONFIG_PACKAGE_busybox is not set', configs[1])
            # A defconfig that reselects an unexpected package must stop us.
            def unsafe_defconfig(*args, **kwargs):
                path = tree / '.config'
                path.write_text(path.read_text() + 'CONFIG_PACKAGE_busybox=y\n')
            with patch.object(self.mod.subprocess, 'run', side_effect=unsafe_defconfig):
                with self.assertRaisesRegex(ValueError, 'outside allowlist'):
                    self.mod.configure_package_build(tree, (ROOT / 'xgp.config').read_text())

    def test_compile_sequence_and_rejection_before_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = pathlib.Path(tmp)
            (tree / '.config').write_text(self.config())
            with patch.object(self.mod.subprocess, 'run') as run:
                self.mod.compile_package_build(tree)
            args = [call.args[0] for call in run.call_args_list]
            self.assertEqual([a[-1] for a in args],
                             ['tools/install', 'toolchain/install', *self.mod.BUILD_TARGETS])
            self.assertTrue(all('NO_DEPS=1' in a and 'DEVELOPER=' in a for a in args[2:]))
            self.assertLess(args.index(next(a for a in args if a[-1] == 'package/utils/lua/compile')),
                            args.index(next(a for a in args if a[-1] == 'package/libs/libubox/compile')))
            (tree / '.config').write_text(self.config() + 'CONFIG_PACKAGE_busybox=y\n')
            with patch.object(self.mod.subprocess, 'run') as run:
                with self.assertRaises(ValueError):
                    self.mod.compile_package_build(tree)
                run.assert_not_called()

    def test_target_forced_firmware_extras_are_tolerated(self):
        # rockchip forces both boot-firmware packages on; they are not built here.
        extras = sorted(self.mod.ALLOWED_EXTRAS)
        cfg = self.mod.package_build_config((ROOT / 'xgp.config').read_text(),
                                            self.mod.BUILD_PACKAGES | set(extras))
        for name in extras:
            self.assertNotIn(f'# CONFIG_PACKAGE_{name} is not set', cfg)
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / '.config'
            path.write_text(cfg + ''.join(f'CONFIG_PACKAGE_{n}=y\n' for n in extras))
            self.mod.check_package_build_config(path)
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / '.config'
            path.write_text(cfg + f'CONFIG_PACKAGE_{extras[0]}=y\nCONFIG_PACKAGE_busybox=y\n')
            with self.assertRaisesRegex(ValueError, 'outside allowlist'):
                self.mod.check_package_build_config(path)

    def test_pinned_subdir_no_deps_blocks_source_union(self):
        fixture = ROOT / 'tests/fixtures/single-package/subdir.mk'
        with tempfile.TemporaryDirectory() as tmp:
            tree = pathlib.Path(tmp)
            (tree / 'Makefile').write_text(f'''
.DEFAULT_GOAL := package/system/procd/compile
DEFAULT_SUBDIR_TARGETS := compile
package/builddirs := system/procd kernel/gpio-button-hotplug
package/builddirs-default := . system/procd kernel/gpio-button-hotplug
package/system/procd/compile := package/kernel/gpio-button-hotplug/compile
warn_eval = $(4)
MESSAGE = echo $(1)
include {fixture}
log_make = @echo $(1) >> visited
$(eval $(call subdir,package))
''')
            subprocess.run(['make', '--no-print-directory'], cwd=tree, check=True, capture_output=True)
            self.assertEqual((tree / 'visited').read_text().splitlines(),
                             ['package/kernel/gpio-button-hotplug', 'package/system/procd'])
            (tree / 'visited').unlink()
            subprocess.run(['make', '--no-print-directory', 'NO_DEPS=1'], cwd=tree,
                           check=True, capture_output=True)
            self.assertEqual((tree / 'visited').read_text().splitlines(), ['package/system/procd'])


if __name__ == '__main__':
    unittest.main()
