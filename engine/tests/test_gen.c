// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the generated module gen (C-TEST-1) and the C side of T-CODEC
// (docs/design/testing.md): converter/tests/test_codec.py encodes with the generated Python, this
// program decodes with the generated C and prints the result in a canonical text form the test
// compares (INV-DATA-5: every instruction decodes or is refused with the runtime's error).
//
//   test_gen                    fixed checks of the decoder and the readers
//   test_gen ops <file>         units: u32 word count, then the words; one line per instruction
//                               "op <pc> <name> <n> <operand words...>" or "err <pc> <US_E_...>"
//   test_gen formats <file>     records: u32 name length, name, u32 size, bytes; one line per record
//                               "<name> <field>=<value>..." (byte arrays in hex)

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "base/us_errors.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "us_test.h"

enum { MAX_FILE = 4194304, MAX_WORDS = MAX_FILE / 4 };

static uint8_t s_file[MAX_FILE];
static uint32_t s_words[MAX_WORDS];

static long read_file(const char *path) {
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return -1;
    }
    size_t n = fread(s_file, 1, sizeof s_file, f);
    int bad = ferror(f) != 0 || n == sizeof s_file;
    if (fclose(f) != 0 || bad) {
        return -1;
    }
    return (long)n;
}

#define PRINT_OPERAND(lower, name) (void)printf(" %" PRIu32, (uint32_t)op->u.lower.name);
#define PRINT_FN(NAME, fields)                                                                                         \
    static void print_##NAME(const us_op_t *op) {                                                                      \
        (void)op;                                                                                                      \
        fields(PRINT_OPERAND)                                                                                          \
    }
US_OPS_LIST(PRINT_FN)
#define PRINT_ENTRY(NAME, fields) [US_OP_##NAME] = print_##NAME,
static void (*const s_print[256])(const us_op_t *op) = {US_OPS_LIST(PRINT_ENTRY)};

static void print_op(uint32_t pc, const us_op_t *op) {
    (void)printf("op %" PRIu32 " %s %" PRIu32, pc, us_ops_name((uint32_t)op->code), op->n);
    s_print[op->code](op);
    for (uint32_t i = 0; i < op->list_count; i++) {
        (void)printf(" %" PRIu32, op->list[i]);
    }
    (void)printf("\n");
}

static void decode_unit(const uint32_t *words, uint32_t n_words) {
    uint32_t pc = 0;
    while (pc < n_words) {
        us_op_t op;
        uint32_t next = 0;
        us_err_t err = us_ops_decode(words, n_words, pc, &op, &next);
        if (err != US_OK) {
            (void)printf("err %" PRIu32 " %s\n", pc, us_err_name(err));
            return;
        }
        print_op(pc, &op);
        pc = next;
    }
}

static int run_ops(const char *path) {
    long size = read_file(path);
    if (size < 0 || size % 4 != 0) {
        return 2;
    }
    uint32_t total = (uint32_t)size / 4u;
    for (uint32_t i = 0; i < total; i++) {
        s_words[i] = us_le32(s_file + (size_t)i * 4u);
    }
    uint32_t at = 0;
    while (at < total) {
        uint32_t n = s_words[at];
        if (n > total - at - 1u) {
            return 2;
        }
        (void)printf("unit\n");
        decode_unit(s_words + at + 1u, n);
        at += 1u + n;
    }
    return 0;
}

static void dump_u8(const char *name, const void *p, uint32_t count) {
    const uint8_t *b = p;
    if (count == 1u) {
        (void)printf(" %s=%u", name, (unsigned)b[0]);
        return;
    }
    (void)printf(" %s=", name);
    for (uint32_t i = 0; i < count; i++) {
        (void)printf("%02x", (unsigned)b[i]);
    }
}

static void dump_i8(const char *name, const void *p, uint32_t count) {
    int8_t v = *(const int8_t *)p;
    (void)count;
    (void)printf(" %s=%d", name, (int)v);
}

static void dump_u16(const char *name, const void *p, uint32_t count) {
    const uint16_t *v = p;
    if (count == 1u) {
        (void)printf(" %s=%u", name, (unsigned)v[0]);
        return;
    }
    (void)printf(" %s=", name); // an array as its little-endian bytes in hex, as the Python side holds it
    for (uint32_t i = 0; i < count; i++) {
        (void)printf("%02x%02x", (unsigned)(v[i] & 0xFFu), (unsigned)(v[i] >> 8u));
    }
}

static void dump_i16(const char *name, const void *p, uint32_t count) {
    int16_t v = *(const int16_t *)p;
    (void)count;
    (void)printf(" %s=%d", name, (int)v);
}

static void dump_u32(const char *name, const void *p, uint32_t count) {
    uint32_t v = *(const uint32_t *)p;
    (void)count;
    (void)printf(" %s=%" PRIu32, name, v);
}

static void dump_i32(const char *name, const void *p, uint32_t count) {
    int32_t v = *(const int32_t *)p;
    (void)count;
    (void)printf(" %s=%" PRId32, name, v);
}

static void dump_u64(const char *name, const void *p, uint32_t count) {
    uint64_t v = *(const uint64_t *)p;
    (void)count;
    (void)printf(" %s=%" PRIu64, name, v);
}

#define DUMP_FIELD(fname, kind, count) dump_##kind(#fname, (const void *)&v.fname, count);
#define DUMP_FN(sname, type, fields, size)                                                                             \
    static int dump_##sname(const char *name, const uint8_t *p, uint32_t len) {                                        \
        if (strcmp(name, #sname) != 0 || len != (size)) {                                                              \
            return 0;                                                                                                  \
        }                                                                                                              \
        type v;                                                                                                        \
        us_##sname##_read(p, &v);                                                                                      \
        (void)printf("%s", #sname);                                                                                    \
        fields(DUMP_FIELD)(void) printf("\n");                                                                         \
        return 1;                                                                                                      \
    }
US_FORMATS_STRUCTS(DUMP_FN)
#define DUMP_CALL(sname, type, fields, size) dump_##sname(name, p, len) ||

static int dump_struct(const char *name, const uint8_t *p, uint32_t len) {
    return US_FORMATS_STRUCTS(DUMP_CALL) 0;
}

static int run_formats(const char *path) {
    long size = read_file(path);
    if (size < 0) {
        return 2;
    }
    uint32_t total = (uint32_t)size;
    uint32_t at = 0;
    char name[64];
    while (at + 4u <= total) {
        uint32_t nlen = us_le32(s_file + at);
        if (nlen >= sizeof name || nlen > total - at - 8u) {
            return 2;
        }
        for (uint32_t i = 0; i < nlen; i++) {
            name[i] = (char)s_file[at + 4u + i];
        }
        name[nlen] = '\0';
        uint32_t len = us_le32(s_file + at + 4u + nlen);
        at += 8u + nlen;
        if (len > total - at || !dump_struct(name, s_file + at, len)) {
            return 2;
        }
        at += len;
    }
    return at == total ? 0 : 2;
}

// fixed checks: one valid instruction of each decoder path and one refusal of each error class
static int self_test(void) {
    us_op_t op;
    uint32_t next = 0;
    const uint32_t jump[] = {(uint32_t)US_OP_JUMP | 1u << 8u, (uint32_t)-2};
    US_TEST_CHECK(us_ops_decode(jump, 2u, 0u, &op, &next) == US_OK && next == 2u && op.u.jump.target == -2);
    const uint32_t reserved[] = {(uint32_t)US_OP_RET | 1u << 16u};
    US_TEST_CHECK(us_ops_decode(reserved, 1u, 0u, &op, &next) == US_E_VM_BAD_HEADER);
    const uint32_t unknown[] = {0xFFu};
    US_TEST_CHECK(us_ops_decode(unknown, 1u, 0u, &op, &next) == US_E_VM_BAD_OP);
    const uint32_t count[] = {(uint32_t)US_OP_JUMP | 2u << 8u, 0u, 0u};
    US_TEST_CHECK(us_ops_decode(count, 3u, 0u, &op, &next) == US_E_VM_BAD_HEADER);
    const uint32_t outside[] = {(uint32_t)US_OP_JUMP | 1u << 8u, 5u};
    US_TEST_CHECK(us_ops_decode(outside, 2u, 0u, &op, &next) == US_E_VM_BAD_OP);
    const uint32_t truncated[] = {(uint32_t)US_OP_JUMP | 1u << 8u};
    US_TEST_CHECK(us_ops_decode(truncated, 1u, 0u, &op, &next) == US_E_VM_BAD_HEADER);
    const uint8_t site[24] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 9, 9, 9, 9, 9, 0x10, 0x20, 0, 0, 1, 0, 0, 0};
    us_key_site_t ks;
    us_key_site_read(site, &ks);
    US_TEST_CHECK(ks.file == 0x0807060504030201ull && ks.src == 0x2010u && ks.kind == 1u && ks.revision[7] == 9u);
    return us_test_result("test_gen");
}

int main(int argc, char **argv) {
    if (argc == 1) {
        return self_test();
    }
    if (argc == 3 && strcmp(argv[1], "ops") == 0) {
        return run_ops(argv[2]);
    }
    if (argc == 3 && strcmp(argv[1], "formats") == 0) {
        return run_formats(argv[2]);
    }
    (void)printf("usage: test_gen [ops|formats <file>]\n");
    return 2;
}
