// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
#include "stats.h"

static void sift_down(uint32_t *a, int start, int end) {
    int root = start;
    while (2 * root + 1 <= end) {
        int child = 2 * root + 1;
        if (child + 1 <= end && a[child] < a[child + 1]) {
            child++;
        }
        if (a[root] < a[child]) {
            const uint32_t t = a[root];
            a[root] = a[child];
            a[child] = t;
            root = child;
        } else {
            return;
        }
    }
}

void u32_sort(uint32_t *a, int n) {
    if (n < 2) {
        return;
    }
    for (int start = (n - 2) / 2; start >= 0; start--) {
        sift_down(a, start, n - 1);
    }
    for (int end = n - 1; end > 0; end--) {
        const uint32_t t = a[0];
        a[0] = a[end];
        a[end] = t;
        sift_down(a, 0, end - 1);
    }
}

uint32_t pct_sorted(const uint32_t *a, int n, int permille) {
    // rank = ceil(permille * n / 1000), 1-based
    long long rank = ((long long)permille * n + 999) / 1000;
    if (rank < 1) {
        rank = 1;
    }
    if (rank > n) {
        rank = n;
    }
    return a[rank - 1];
}

void summarize(uint32_t *a, int n, Summary *s) {
    s->n = n;
    if (n <= 0) {
        s->min = s->p50 = s->p99 = s->max = 0;
        s->mean_milli = 0;
        return;
    }
    u32_sort(a, n);
    unsigned long long sum = 0;
    for (int i = 0; i < n; i++) {
        sum += a[i];
    }
    s->min = a[0];
    s->max = a[n - 1];
    s->p50 = pct_sorted(a, n, 500);
    s->p99 = pct_sorted(a, n, 990);
    s->mean_milli = (long long)((sum * 1000ull) / (unsigned long long)n);
}
