/* Never raises a signal, runs as PID1, or calls the real reboot syscall. */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <ucontext.h>
#include <unistd.h>
#include <stdarg.h>

static char output[65536];
static size_t used;
static int absent, same_device, bad_component, interrupted, short_write, blocked;
static int core_enabled, core_armed, core_raised;
static int maps_left, syncs, sleeps, reboots, write_calls;
static jmp_buf escape;
static int fake_open(const char *path, int flags, ...)
{
    assert(!(flags & O_CREAT));
    if (!strcmp(path, "/mnt/ssd0")) return absent ? -1 : 10;
    if (!strcmp(path, "/mnt")) return 11;
    if (!strcmp(path, "/dev/kmsg")) return 12;
    if (!strcmp(path, "/proc/self/maps")) return 13;
    assert(0); return -1;
}
static int fake_openat(int dir, const char *path, int flags, ...)
{
    assert(flags & O_NOFOLLOW);
    assert(!(flags & O_CREAT));
    if (bad_component) return -1;
    if (dir == 10) { assert(!strcmp(path, "hermes_arm64")); return 14; }
    if (dir == 14) { assert(!strcmp(path, "logs")); return 15; }
    if (dir == 15 && !strcmp(path, "procd-core-enable")) return core_enabled ? 17 : -1;
    assert(dir == 15 && !strcmp(path, "procd-crash.log"));
    assert((flags & (O_APPEND | O_NONBLOCK)) == (O_APPEND | O_NONBLOCK));
    return 16;
}
static int fake_fstat(int fd, struct stat *st)
{
    memset(st, 0, sizeof(*st));
    st->st_dev = fd == 11 || same_device ? 1 : 2;
    st->st_mode = (fd == 16 || fd == 17) ? S_IFREG | 0600 : S_IFDIR | 0700;
    return 0;
}
static int fake_close(int fd) { (void)fd; return 0; }
static ssize_t fake_write(int fd, const void *buf, size_t len)
{
    ++write_calls;
    if (interrupted) { --interrupted; errno = EINTR; return -1; }
    if (blocked && fd == 16) { errno = EAGAIN; return -1; }
    if (short_write && len > 7) len = 7;
    assert(used + len < sizeof(output));
    memcpy(output + used, buf, len); used += len; output[used] = 0;
    return (ssize_t)len;
}
static ssize_t fake_read(int fd, void *buf, size_t len)
{
    assert(fd == 13);
    if (maps_left-- <= 0) return 0;
    memset(buf, 'M', len); return (ssize_t)len;
}
static void fake_sync(void) { ++syncs; }
static unsigned fake_sleep(unsigned n) { assert(n == 2); ++sleeps; return 0; }
static int fake_reboot(int cmd)
{
    if (cmd == RB_DISABLE_CAD) return 0;
    assert(cmd == RB_AUTOBOOT); ++reboots; longjmp(escape, 1);
}
static int alt_failed, crash_actions;
static pid_t fake_getpid(void) { return 1; }
static void (*fake_signal(int signo, void (*handler)(int)))(int)
{
    if (signo == SIGPIPE) { assert(handler == SIG_IGN); return SIG_IGN; }
    assert(signo == SIGSEGV && handler == SIG_DFL);
    core_armed |= 2;
    return SIG_DFL;
}
static int fake_setrlimit(int res, const struct rlimit *rl)
{
    assert(res == RLIMIT_CORE && rl->rlim_cur == RLIM_INFINITY);
    core_armed |= 1;
    return 0;
}
static int fake_sigprocmask(int how, const sigset_t *set, sigset_t *old)
{
    assert(how == SIG_UNBLOCK && !old && set);
    core_armed |= 4;
    return 0;
}
static int fake_raise(int signo)
{
    assert(signo == SIGSEGV);
    core_raised = 1;
    return 0; /* a real raise() would not return; the fallback reboot must still run */
}
static int fake_sigaltstack(const stack_t *ss, stack_t *old)
{
    assert(!old && ss->ss_size == 65536 && !((uintptr_t)ss->ss_sp % 16));
    return alt_failed ? -1 : 0;
}
static int fake_sigaction(int signo, const struct sigaction *sa, struct sigaction *old)
{
    assert(!old);
    if (signo == SIGSEGV || signo == SIGBUS) {
        ++crash_actions;
        assert(!!(sa->sa_flags & SA_ONSTACK) == !alt_failed);
    }
    return 0;
}
/* Synthetic Linux ARM64 context; actual target branch is also cross-compiled. */
typedef struct { struct { unsigned long regs[31], sp, pc, pstate; } uc_mcontext; } synthetic_context;
#define ucontext_t synthetic_context
#define __aarch64__ 1
#define open fake_open
#define openat fake_openat
#define fstat fake_fstat
#define close fake_close
#define write fake_write
#define read fake_read
#define sync fake_sync
#define sleep fake_sleep
#define reboot fake_reboot
#define getpid fake_getpid
#define signal(...) fake_signal(__VA_ARGS__)
#define sigaltstack fake_sigaltstack
#define sigaction(...) fake_sigaction(__VA_ARGS__)
#define setrlimit fake_setrlimit
#define sigprocmask fake_sigprocmask
#define raise fake_raise
#include "signal.c"

static void run(int missing, int same, int bad, int intr, int partial, int block, int maps)
{
    siginfo_t si = {0};
    synthetic_context uc = {0};
    absent = missing; same_device = same; bad_component = bad;
    interrupted = intr; short_write = partial; blocked = block; maps_left = maps;
    used = 0; syncs = sleeps = reboots = write_calls = 0; crash_busy = 0;
    si.si_signo = SIGSEGV; si.si_code = -6; si.si_addr = (void *)(uintptr_t)0xdeadbeef;
    uc.uc_mcontext.pc = 0x1234; uc.uc_mcontext.regs[30] = 0x5678; uc.uc_mcontext.sp = 0x9abc;
    if (!setjmp(escape)) signal_crash(SIGSEGV, &si, &uc);
    assert(syncs == 1 && sleeps == 1 && reboots == 1);
    if (intr <= 128) assert(strstr(output, "Rebooting as procd has crashed"));
    if (intr > 128) { assert(write_calls <= 256 && !used); return; }
    assert(strstr(output, "signo=11 code=-6 addr=0xdeadbeef"));
    assert(strstr(output, "pc=0x1234 lr=0x5678 sp=0x9abc"));
    assert(used < 20000);
}
static void run_core(void)
{
    siginfo_t si = {0};
    synthetic_context uc = {0};
    absent = same_device = bad_component = interrupted = short_write = blocked = 0;
    maps_left = 0; used = 0; syncs = sleeps = reboots = write_calls = 0;
    crash_busy = 0; core_armed = core_raised = 0;
    si.si_signo = SIGSEGV; si.si_code = 1; si.si_addr = (void *)(uintptr_t)0x8;
    if (!setjmp(escape)) signal_crash(SIGSEGV, &si, &uc);
    assert(core_armed == 7 && core_raised == 1); /* rlimit, SIG_DFL, unblock, raise */
    assert(reboots == 1);                        /* fake raise returns: reboot fallback */
    assert(strstr(output, "signo=11 code=1 addr=0x8"));
}
int main(void)
{
    struct crash_buf b = { .used = 0 };
    alt_failed = 1; procd_signal(); assert(crash_actions == 2);
    alt_failed = 0; procd_signal(); assert(crash_actions == 4);
    crash_signed(&b, (-2147483647 - 1)); crash_text(&b, " ");
    crash_hex(&b, UINT64_MAX);
    assert(b.used == strlen("-2147483648 0xffffffffffffffff"));
    assert(!memcmp(b.bytes, "-2147483648 0xffffffffffffffff", b.used));
    for (int i = 0; i < 2000; ++i) crash_text(&b, "x");
    assert(b.used == sizeof(b.bytes));
    crash_hex(&b, UINT64_MAX); assert(b.used == sizeof(b.bytes));
    run(0, 0, 0, 2, 1, 0, 0); /* EINTR + partial writes */
    assert(strstr(output, "sink=ssd"));
    run(1, 0, 0, 0, 0, 0, 0); assert(strstr(output, "sink=kmsg"));
    run(0, 1, 0, 0, 0, 0, 0); assert(strstr(output, "sink=kmsg"));
    run(0, 0, 1, 0, 0, 0, 0); assert(strstr(output, "sink=kmsg"));
    run(0, 0, 0, 0, 0, 1, 0); assert(strstr(output, "sink=kmsg"));
    run(0, 0, 0, 0, 0, 0, 10000); assert(strstr(output, "maps-end (may be truncated)"));
    run(1, 0, 0, 10000, 0, 0, 0); /* retry budget: no hang */
    core_enabled = 1; run_core(); core_enabled = 0;
    core_armed = core_raised = 0;
    run(0, 0, 0, 0, 0, 0, 0); assert(core_armed == 0 && core_raised == 0); /* opt-in only */
    interrupted = 0; used = 0; maps_left = 0;
    crash_report(SIGBUS, NULL, NULL);
    assert(strstr(output, "signo=7 code=0 addr=0x0"));
    assert(!strstr(output, " pc="));
    crash_busy = 1; used = 0; syncs = sleeps = reboots = 0;
    if (!setjmp(escape)) signal_crash(SIGBUS, NULL, NULL);
    assert(reboots == 1 && syncs == 0 && sleeps == 0 && used == 0);
    puts("C harness: register/formatter/IO/fallback/maps/altstack/reboot/recursion checks PASS");
    return 0;
}
