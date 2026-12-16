// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The compiler extensions the runtime may use (docs/design/style.md C-STD-1): the code is C11 for two
// compilers, psp-gcc and Apple clang, and reaches a GCC extension only through one of these macros.
// Every macro works on any thread and has no run-time cost beyond what its name says.

#ifndef US_COMPILER_H
#define US_COMPILER_H

// Aligns a type or an object to `n` bytes (a power of two), e.g. us_dma_buf_t to the DMA granule of
// spec/modules.toml runtime.mem.params.dma_align_bytes (C-MEM-2).
#define US_ALIGNED(n) __attribute__((aligned(n)))

// Marks a function whose result must be used: every function that can fail returns us_err_t and is
// declared with it (C-ERR-1); the build turns an ignored result into an error (-Werror).
#define US_MUST_CHECK __attribute__((warn_unused_result))

// Tells the compiler that the condition `x` is almost always true (a hot-path hint); evaluates to `x`
// converted to 0 or 1.
#define US_LIKELY(x) __builtin_expect(!!(x), 1)

// Marks a function that never returns (the fatal error path).
#define US_NORETURN __attribute__((noreturn))

// Names the threads of spec/modules.toml [meta.threads] that may call the function declared after it
// (`main`, `loader`, `audio`, `wdog`, `cb`, or `any`); expands to nothing. `tools/lint.py thr` checks
// over the call graph that every caller runs only on threads its callee allows (C-THR-2).
#define US_THREADS(...)

// Reads `*p` with acquire ordering: what the writer stored before its US_STORE_REL of `*p` is visible
// after this read. The one way to read a field another thread writes (C-THR-2); `p` points to an
// aligned scalar of at most 32 bits on the PSP (a 64-bit access is not atomic there).
#define US_LOAD_ACQ(p) __atomic_load_n((p), __ATOMIC_ACQUIRE)

// Writes `v` to `*p` with release ordering: every store before it is visible to a thread that reads
// `*p` with US_LOAD_ACQ and sees `v`. The one way to publish a single-writer field (C-THR-2).
#define US_STORE_REL(p, v) __atomic_store_n((p), (v), __ATOMIC_RELEASE)

// Stops the program at once with a trap instruction: the last resort of the fatal path when nothing
// else can run (base/us_assert.c, after the panic hook).
#define US_TRAP() __builtin_trap()

// The base name of the source file being compiled ("mem.c"): engine sources have unique base names
// (tools/psp.mk builds objects by base name), so it identifies the file in a crash record (C-ERR-3).
#define US_FILE_NAME __FILE_NAME__

#endif // US_COMPILER_H
