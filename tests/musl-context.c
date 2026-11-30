/* Compile-only ABI probe using the actual musl v1.2.5 ARM64 header. No libc. */
typedef __SIZE_TYPE__ size_t;
typedef unsigned long sigset_t[16];
typedef struct { void *ss_sp; int ss_flags; size_t ss_size; } stack_t;
#include "fixtures/musl-aarch64-signal.h"
_Static_assert(sizeof(unsigned long) == 8, "requires AArch64 LP64");
_Static_assert(__builtin_offsetof(mcontext_t, regs) == sizeof(unsigned long), "fault address precedes regs");
_Static_assert(__builtin_offsetof(mcontext_t, sp) == 32 * sizeof(unsigned long), "SP ABI");
_Static_assert(__builtin_offsetof(mcontext_t, pc) == 33 * sizeof(unsigned long), "PC ABI");
_Static_assert(__builtin_offsetof(mcontext_t, pstate) == 34 * sizeof(unsigned long), "PSTATE ABI");
unsigned long probe(ucontext_t *uc)
{
    return uc->uc_mcontext.pc ^ uc->uc_mcontext.regs[30] ^ uc->uc_mcontext.sp;
}
