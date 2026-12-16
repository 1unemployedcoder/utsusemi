// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Result-file formatter: one `key=value` per line into a caller-owned buffer.
// Keys are restricted to [a-z0-9._-] (anything else becomes '_'); values never contain
// a newline. Fixed-point values are printed without floating point. Pure C, host-tested.
#ifndef BENCH_FMT_H
#define BENCH_FMT_H

#include <stddef.h>
#include <stdint.h>

typedef struct {
    char *buf;
    size_t cap;
    size_t len;      // bytes in buf
    int overflow;    // set when a line did not fit (that line is dropped whole)
    char prefix[96]; // prepended to every key
} KvBuf;

void kv_init(KvBuf *kb, char *buf, size_t cap);
void kv_set_prefix(KvBuf *kb, const char *prefix);

// Each returns 0 on success, -1 if the line did not fit.
int kv_str(KvBuf *kb, const char *key, const char *value);
int kv_int(KvBuf *kb, const char *key, long long v);
int kv_hex32(KvBuf *kb, const char *key, uint32_t v);
// v is in thousandths; printed as [-]I.FFF
int kv_milli(KvBuf *kb, const char *key, long long v);

// Formats thousandths into out (at least 24 bytes). Returns out.
char *fmt_milli(char *out, size_t n, long long v);

// Text accumulated since the last kv_clear(); the caller writes it out, then clears.
const char *kv_pending(const KvBuf *kb, size_t *n);
void kv_clear(KvBuf *kb);

#endif
