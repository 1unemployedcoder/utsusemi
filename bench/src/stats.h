// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Sample statistics for timing arrays (pure C, host-tested).
#ifndef BENCH_STATS_H
#define BENCH_STATS_H

#include <stdint.h>

typedef struct {
    int n;
    uint32_t min, p50, p99, max;
    long long mean_milli; // mean in thousandths of the sample unit
} Summary;

// In-place ascending heap sort (no recursion, no allocation).
void u32_sort(uint32_t *a, int n);
// Nearest-rank percentile of a sorted array: the smallest value with at least
// permille/1000 of the samples at or below it. n > 0.
uint32_t pct_sorted(const uint32_t *a, int n, int permille);
// Sorts `a` and fills `s`. n == 0 gives all zeros.
void summarize(uint32_t *a, int n, Summary *s);

#endif
