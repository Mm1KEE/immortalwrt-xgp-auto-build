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
            source = (tmp / 'signal.c').read_text()
            self.assertIn('sync();\n\tsleep(2);\n\treboot(RB_AUTOBOOT);', source)
            self.assertNotIn('fflush(stderr)', source)
            self.assertIn('uc_mcontext', (tmp / 'crash-forensics.h').read_text())


if __name__ == '__main__':
    unittest.main()
