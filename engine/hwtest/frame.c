// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work, after the Stage 0 bench pattern (bench/README.md "Results", "Breadcrumbs and watchdog").
// The frame's services (hw.h): the result file, breadcrumbs, seeds, verdicts and branches, the run's state and the
// statistics. Pending lines are kept in RAM and appended to the file at each breadcrumb, verdict and flush, the
// file closed every time, so what was written survives a freeze.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <pspiofilemgr.h>
#include <psprtc.h>

#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_tests.h"
#include "hw.h"
#include "hw_int.h"
#include "sys/sys.h"

#define PENDING_BYTES 16384u
#define SEEDS_MAX     32u
#define KEY_BYTES     64u
#define PATH_BYTES    256u
#define DIR_BYTES     128u

static struct {
    char path[PATH_BYTES];
    char pending[PENDING_BYTES];
    uint32_t used;
    uint32_t stages;
    char seed_key[SEEDS_MAX][KEY_BYTES];
    uint32_t seed_value[SEEDS_MAX];
    uint32_t seeds;
    uint64_t last_power_tick_us;
    uint32_t suspends;
    uint32_t resumes;
    uint32_t passed;
    uint32_t failed;
    char branch[HW_ITEMS][8];
    char dir[DIR_BYTES];
    char data[DIR_BYTES]; // the card's data: the package, c3pack.bin, the media (hw_data_dir)
    bool smoke;
} s;

// ---- the file --------------------------------------------------------------------------------------

void hw_frame_open(void) {
    char dir[DIR_BYTES + 16u];
    (void)snprintf(dir, sizeof dir, "%s/results", s.dir);
    (void)sceIoMkdir(dir, 0777);
    ScePspDateTime t;
    memset(&t, 0, sizeof t);
    (void)sceRtcGetCurrentClockLocalTime(&t);
    (void)snprintf(s.path, sizeof s.path, "%s/check3_%04u%02u%02u_%02u%02u%02u.txt", dir, (unsigned)t.year,
                   (unsigned)t.month, (unsigned)t.day, (unsigned)t.hour, (unsigned)t.minute, (unsigned)t.second);
}

const char *hw_result_name(void) {
    const char *slash = strrchr(s.path, '/');
    return slash != NULL ? slash + 1 : s.path;
}

void hw_flush(void) {
    if (s.used == 0u || s.path[0] == '\0') {
        return;
    }
    FILE *f = fopen(s.path, "a");
    if (f != NULL) {
        (void)fwrite(s.pending, 1, s.used, f);
        (void)fclose(f);
    }
    s.used = 0;
}

void hw_put(const char *key, const char *value) {
    const uint32_t need = (uint32_t)(strlen(key) + strlen(value) + 2u);
    if (s.used + need >= PENDING_BYTES) {
        hw_flush();
    }
    const int n = snprintf(s.pending + s.used, PENDING_BYTES - s.used, "%s=%s\n", key, value);
    if (n > 0 && (uint32_t)n < PENDING_BYTES - s.used) {
        s.used += (uint32_t)n;
    }
}

void hw_put_u(const char *key, uint32_t value) {
    char v[16];
    (void)snprintf(v, sizeof v, "%lu", (unsigned long)value);
    hw_put(key, v);
}

void hw_put_i(const char *key, int32_t value) {
    char v[16];
    (void)snprintf(v, sizeof v, "%ld", (long)value);
    hw_put(key, v);
}

void hw_put_x(const char *key, uint32_t value) {
    char v[16];
    (void)snprintf(v, sizeof v, "0x%08lx", (unsigned long)value);
    hw_put(key, v);
}

void hw_stage(const char *name) {
    char v[96];
    s.stages++;
    (void)snprintf(v, sizeof v, "%lu:%s", (unsigned long)s.stages, name);
    hw_put("stage", v);
    hw_flush();
    us_diag_breadcrumb("check3", name, NULL);
}

void hw_skip(const char *key, const char *why) {
    char v[160];
    (void)snprintf(v, sizeof v, "skipped: %s", why);
    hw_put(key, v);
}

// ---- seeds -----------------------------------------------------------------------------------------

void hw_seeds_load(void) {
    char path[PATH_BYTES];
    (void)snprintf(path, sizeof path, "%s/seed.txt", hw_dir());
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return;
    }
    char line[128];
    while (s.seeds < SEEDS_MAX && fgets(line, sizeof line, f) != NULL) {
        char *eq = strchr(line, '=');
        if (eq == NULL || (size_t)(eq - line) >= KEY_BYTES) {
            continue;
        }
        *eq = '\0';
        memcpy(s.seed_key[s.seeds], line, (size_t)(eq - line) + 1u);
        s.seed_value[s.seeds] = (uint32_t)strtoul(eq + 1, NULL, 10);
        s.seeds++;
    }
    (void)fclose(f);
    hw_put_u("c3.seeds", s.seeds);
}

uint32_t hw_seed(const char *key, uint32_t value) {
    uint32_t v = value;
    for (uint32_t i = 0; i < s.seeds; i++) {
        if (strcmp(s.seed_key[i], key) == 0) {
            char k[KEY_BYTES + 8];
            (void)snprintf(k, sizeof k, "seeded.%s", key);
            hw_put_u(k, value);
            v = s.seed_value[i];
        }
    }
    return v;
}

uint32_t hw_measure(const char *key, uint32_t measured) {
    const uint32_t v = hw_seed(key, measured);
    hw_put_u(key, v);
    return v;
}

// ---- verdicts and branches -------------------------------------------------------------------------

void hw_verdict(const char *key, bool pass, const char *why) {
    s.passed += pass ? 1u : 0u;
    s.failed += pass ? 0u : 1u;
    hw_put(key, pass ? "pass" : "fail");
    if (!pass) {
        char k[KEY_BYTES + 8];
        (void)snprintf(k, sizeof k, "%s.why", key);
        hw_put(k, why);
    }
    hw_flush();
}

void hw_branch(uint32_t item, const char *branch, const char *why) {
    if (item < HW_ITEMS) {
        (void)snprintf(s.branch[item], sizeof s.branch[item], "%s", branch);
    }
    char k[32];
    (void)snprintf(k, sizeof k, "c3.item%lu.branch", (unsigned long)item);
    hw_put(k, branch);
    (void)snprintf(k, sizeof k, "c3.item%lu.why", (unsigned long)item);
    hw_put(k, why);
    hw_flush();
}

void hw_verdict_counts(uint32_t *passed, uint32_t *failed) {
    *passed = s.passed;
    *failed = s.failed;
}

const char *hw_branch_of(uint32_t item) {
    return item < HW_ITEMS ? s.branch[item] : "";
}

// ---- the run ---------------------------------------------------------------------------------------

void hw_run_init(const char *dir, const char *data, bool smoke) {
    (void)snprintf(s.dir, sizeof s.dir, "%s", dir);
    (void)snprintf(s.data, sizeof s.data, "%s", data);
    s.smoke = smoke;
}

const char *hw_dir(void) {
    return s.dir;
}

const char *hw_data_dir(void) {
    return s.data;
}

bool hw_smoke(void) {
    return s.smoke;
}

void hw_tick(void) {
    us_diag_heartbeat();
    const uint64_t now = us_sys_time_us();
    if (now - s.last_power_tick_us > 1000000u) {
        (void)us_sys_power_tick();
        s.last_power_tick_us = now;
    }
    const us_sys_events_t e = us_sys_poll_events();
    s.suspends += e.suspend ? 1u : 0u;
    s.resumes += e.resume ? 1u : 0u;
    if (e.exit) {
        hw_put("c3.exit", "HOME: the run stopped here");
        hw_flush();
        us_diag_wdog_disarm();
        us_sys_exit();
    }
}

void hw_sleep_counts(uint32_t *suspends, uint32_t *resumes) {
    *suspends = s.suspends;
    *resumes = s.resumes;
}

uint64_t hw_now_us(void) {
    return us_sys_time_us();
}

uint64_t hw_wall_ms(void) {
    u64 tick = 0;
    (void)sceRtcGetCurrentTick(&tick);
    const uint32_t res = sceRtcGetTickResolution();
    return res != 0u ? (uint64_t)(tick / (res / 1000u)) : 0u;
}

uint32_t hw_rand(uint32_t *state) {
    uint32_t x = *state;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *state = x;
    return x;
}

uint32_t hw_frames(void) {
    return hw_smoke() ? 4u : US_TESTS_CHECK3_FRAMES;
}

// ---- statistics ------------------------------------------------------------------------------------

hw_stats_t hw_stats(uint32_t *v, uint32_t n) {
    // Shell sort: no allocation, a few thousand values at most
    for (uint32_t gap = n / 2u; gap > 0u; gap /= 2u) {
        for (uint32_t i = gap; i < n; i++) {
            const uint32_t x = v[i];
            uint32_t j = i;
            while (j >= gap && v[j - gap] > x) {
                v[j] = v[j - gap];
                j -= gap;
            }
            v[j] = x;
        }
    }
    hw_stats_t st = {.n = n};
    if (n > 0u) {
        st.min = v[0];
        st.p50 = v[(n - 1u) / 2u];
        st.p99 = v[(n * 99u + 99u) / 100u - 1u];
        st.max = v[n - 1u];
    }
    return st;
}

void hw_put_stats(const char *key, const hw_stats_t *st) {
    char k[KEY_BYTES + 8];
    (void)snprintf(k, sizeof k, "%s.n", key);
    hw_put_u(k, st->n);
    (void)snprintf(k, sizeof k, "%s.min", key);
    hw_put_u(k, st->min);
    (void)snprintf(k, sizeof k, "%s.p50", key);
    hw_put_u(k, st->p50);
    (void)snprintf(k, sizeof k, "%s.p99", key);
    hw_put_u(k, st->p99);
    (void)snprintf(k, sizeof k, "%s.max", key);
    hw_put_u(k, st->max);
}
