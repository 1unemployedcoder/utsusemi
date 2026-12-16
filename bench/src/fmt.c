// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
#include "fmt.h"

#include <stdio.h>
#include <string.h>

void kv_init(KvBuf *kb, char *buf, size_t cap) {
    kb->buf = buf;
    kb->cap = cap;
    kb->len = 0;
    kb->overflow = 0;
    kb->prefix[0] = '\0';
    if (cap > 0) {
        buf[0] = '\0';
    }
}

void kv_set_prefix(KvBuf *kb, const char *prefix) {
    size_t n = strlen(prefix);
    if (n >= sizeof(kb->prefix)) {
        n = sizeof(kb->prefix) - 1;
    }
    memcpy(kb->prefix, prefix, n);
    kb->prefix[n] = '\0';
}

static char key_char(char c) {
    if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-') {
        return c;
    }
    if (c >= 'A' && c <= 'Z') {
        return (char)(c - 'A' + 'a');
    }
    return '_';
}

int kv_str(KvBuf *kb, const char *key, const char *value) {
    const size_t np = strlen(kb->prefix), nk = strlen(key), nv = strlen(value);
    const size_t need = np + nk + 1 + nv + 1; // key '=' value '\n'
    if (kb->len + need + 1 > kb->cap) {
        kb->overflow = 1;
        return -1;
    }
    char *p = kb->buf + kb->len;
    for (size_t i = 0; i < np; i++) {
        *p++ = key_char(kb->prefix[i]);
    }
    for (size_t i = 0; i < nk; i++) {
        *p++ = key_char(key[i]);
    }
    *p++ = '=';
    for (size_t i = 0; i < nv; i++) {
        const char c = value[i];
        *p++ = (c == '\n' || c == '\r') ? ' ' : c;
    }
    *p++ = '\n';
    *p = '\0';
    kb->len += need;
    return 0;
}

int kv_int(KvBuf *kb, const char *key, long long v) {
    char tmp[32];
    snprintf(tmp, sizeof(tmp), "%lld", v);
    return kv_str(kb, key, tmp);
}

int kv_hex32(KvBuf *kb, const char *key, uint32_t v) {
    char tmp[16];
    snprintf(tmp, sizeof(tmp), "0x%08x", (unsigned)v);
    return kv_str(kb, key, tmp);
}

char *fmt_milli(char *out, size_t n, long long v) {
    const int neg = v < 0;
    // Work in unsigned to survive LLONG_MIN.
    unsigned long long u = neg ? 0ull - (unsigned long long)v : (unsigned long long)v;
    snprintf(out, n, "%s%llu.%03llu", neg ? "-" : "", u / 1000ull, u % 1000ull);
    return out;
}

int kv_milli(KvBuf *kb, const char *key, long long v) {
    char tmp[32];
    fmt_milli(tmp, sizeof(tmp), v);
    return kv_str(kb, key, tmp);
}

const char *kv_pending(const KvBuf *kb, size_t *n) {
    *n = kb->len;
    return kb->buf;
}

void kv_clear(KvBuf *kb) {
    kb->len = 0;
    if (kb->cap > 0) {
        kb->buf[0] = '\0';
    }
}
