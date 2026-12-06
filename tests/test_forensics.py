#!/usr/bin/env python3
"""Offline: apply the real patch to pinned source, compile/run without PID1."""
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class ForensicsTest(unittest.TestCase):
    def test_patched_signal_and_io(self):
        patch = ROOT / 'patches/procd/900-crash-forensics.patch'
        self.assertTrue(patch.is_file(), 'missing crash forensics patch')
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / 'signal.c').write_bytes((ROOT / 'tests/fixtures/signal.c').read_bytes())
            subprocess.run(['git', 'apply', '--check', str(patch)], cwd=tmp, check=True)
            subprocess.run(['git', 'apply', str(patch)], cwd=tmp, check=True)
            (tmp / 'procd.h').write_text('#include <signal.h>\n#include <stdio.h>\n#define LOG(...) ((void)0)\n#define ERROR(...) ((void)0)\n#define DEBUG(level, ...) do { if (0) fprintf(stderr, __VA_ARGS__); } while (0)\n#define procd_shutdown(x) ((void)(x))\n')
            subprocess.run(['cc', '-std=c11', '-D_GNU_SOURCE', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-I', str(tmp), str(ROOT / 'tests/harness.c'), '-o', str(tmp / 'test')], check=True)
            subprocess.run([str(tmp / 'test')], check=True)
            # Cross-compile the actual ARM64 register-access branch (glibc headers;
            # musl ABI layout is checked separately against the vendored v1.2.5 header).
            subprocess.run(['aarch64-linux-gnu-gcc', '-std=c11', '-D_GNU_SOURCE', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-I', str(tmp), '-c', str(tmp / 'signal.c'), '-o', str(tmp / 'signal.o')], check=True)
            subprocess.run(['aarch64-linux-gnu-gcc', '-std=c11', '-D_GNU_SOURCE', '-Wall', '-Wextra', '-Werror', '-c', str(ROOT / 'tests/musl-context.c'), '-o', str(tmp / 'musl-context.o')], check=True)
            # The non-aarch64 branch of crash_header must compile too: the harness
            # forces __aarch64__, so a stray #endif or duplicated helper there
            # would otherwise only break on the real ARM64 build.
            subprocess.run(['cc', '-std=c11', '-D_GNU_SOURCE', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-I', str(tmp), '-c', str(tmp / 'signal.c'), '-o', str(tmp / 'signal-other-arch.o')], check=True)
            source = (tmp / 'signal.c').read_text()
            self.assertIn('sync();\n\tsleep(2);\n\treboot(RB_AUTOBOOT);', source)
            # The daemon.err marker and the "procd: reboot" line stay in the log;
            # host-side log matching and past incident reports depend on them.
            self.assertIn('LOG("reboot\\n");', source)
            self.assertIn('fflush(stderr)', source)
            self.assertIn('ERROR("Rebooting as procd has crashed\\n");', source)
            header = (tmp / 'crash-forensics.h').read_text()
            self.assertIn('uc_mcontext', header)
            self.assertIn('procd-core-enable', header)  # opt-in gate file
            self.assertIn('crash_core_optin', header)

    def test_upstream_backports_apply(self):
        """Backports must apply to the pinned 42d3937 sources, not to master."""
        import shutil
        fixtures = ROOT / 'tests/fixtures/procd-42d3937/service'
        with tempfile.TemporaryDirectory() as tmp:
            tree = pathlib.Path(tmp)
            (tree / 'service').mkdir()
            for name in ('service.c', 'instance.c'):
                shutil.copyfile(fixtures / name, tree / 'service' / name)
            for name in ('901-service-trigger-free.patch', '902-instance-param-type-guards.patch',
                         '903-service-data-uaf.patch'):
                patch = ROOT / 'patches/procd' / name
                self.assertTrue(patch.is_file(), name)
                subprocess.run(['git', 'apply', '--check', str(patch)], cwd=tree, check=True)
                subprocess.run(['git', 'apply', str(patch)], cwd=tree, check=True)
            service = (tree / 'service/service.c').read_text()
            body = service[service.index('service_delete(struct service *s'):]
            body = body[:body.index('\n}')]
            self.assertIn('trigger_del(s);', body)
            self.assertIn('s->trigger = NULL;', body)
            # 903: the data trigger must run before s->data is freed, otherwise
            # blobmsg_name() reads the name out of released memory (observed crash).
            data = service[service.index('service_update_data(struct service *s'):]
            data = data[:data.index('\n}')]
            self.assertLess(data.index('service_data_trigger(&s->data_blob);'),
                            data.index('free(s->data);'))
            instance = (tree / 'service/instance.c').read_text()
            guard = ('if (blobmsg_type(cur2) != BLOBMSG_TYPE_STRING)\n'
                     '\t\t\t\tcontinue;\n'
                     '\t\t\tvals[i] = atoi(blobmsg_get_string(cur2));')
            self.assertEqual(instance.count(guard), 2)  # respawn + watchdog
            self.assertNotIn('(i >= 3) && (blobmsg_type(cur2) == BLOBMSG_TYPE_STRING)', instance)


if __name__ == '__main__':
    unittest.main()
