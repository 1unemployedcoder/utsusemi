// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The slice run's host program (us_test_slice.h; C-TEST-1). Without arguments: the driver on a hand-assembled package
// (synthetic data only, G-DATA-1): its plan read, its session run as the trace oracle to its stop op's end, every op
// in its trace, each dump taken from the last frame drawn before its scene time (the frame shown then; testing.md
// section 4), its results. `run <package dir> <plan> <out dir>`: the same run on a package the converter wrote (the
// real one, tools/slice.py, outside the gate), with the product's frame loop, render's residency and the loader
// pumped at every frame (instant reads: a stall is a read no plan asked for in time).

#include "us_test_app.h"
#include "us_test_slice.h"

// The host's run: boots the package in `dir` with the driver's hooks, runs frames until the run ends; its error.
static us_err_t host_run(const char *dir) {
    us_sys_host_reset();
    us_io_host_reset();
    us_dlg_host_reset();
    us_pad_host_reset();
    us_snd_host_reset();
    us_app_env_t env = {0};
    sl_env(&env);
    us_test_join(env.root, sizeof env.root, dir, "/");
    us_test_join(env.crash, sizeof env.crash, "/dev/", "null");
    us_err_t err = us_app_boot(&env);
    us_panic_set_hook(panic);
    if (err == US_OK && !loader_start()) {
        err = US_E_THREAD;
    }
    while (err == US_OK && !s_sl.done && us_app_stats().error == US_OK) {
        pump();
        us_sys_host_advance_us(US_VM_VBLANK_US);
        if (us_app_frame() != US_APP_CONTINUE) {
            break;
        }
        us_gpu_host_forget(); // the frame's GE calls: the host's record holds a frame's, not a session's
    }
    return err;
}

static uint32_t get32(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8u | (uint32_t)p[2] << 16u | (uint32_t)p[3] << 24u;
}

// The plan: the root, the stop at the second WAIT's end, a dump at the session's first instant (late: no frame is
// drawn before it), one between two vblanks, one on a vblank, one inside the second wait.
static const uint64_t k_at[4] = {0, 50000u, (uint64_t)3u * US_VM_VBLANK_US, 250000u};

static bool write_plan(const char *plan) {
    char text[256];
    size_t n = 0;
    sl_cat(text, sizeof text, &n, "root 0\nstop WAIT 2\n");
    for (uint32_t k = 0; k < 4u; k++) {
        sl_cat(text, sizeof text, &n, "dump ");
        sl_cat_u(text, sizeof text, &n, k_at[k]);
        sl_cat(text, sizeof text, &n, " ");
        sl_cat_u(text, sizeof text, &n, 7u + k);
        sl_cat(text, sizeof text, &n, "\n");
    }
    FILE *f = fopen(plan, "w");
    if (f == NULL) {
        return false;
    }
    const bool ok = fputs(text, f) >= 0;
    return fclose(f) == 0 && ok;
}

// The trace's lines: how many, and whether the second is the second wait's (100 ms to 300 ms) and the last a WAIT.
static void check_trace(const char *path) {
    FILE *f = fopen(path, "r");
    US_TEST_CHECK(f != NULL);
    if (f == NULL) {
        return;
    }
    char line[128];
    uint32_t n = 0;
    while (fgets(line, sizeof line, f) != NULL) {
        if (strncmp(line, "op ", 3) != 0) { // a capture's lines after its op (test_play.c's host run's)
            US_TEST_CHECK(strncmp(line, "cap", 3) == 0 || strncmp(line, "text ", 5) == 0);
            continue;
        }
        US_TEST_CHECK(strncmp(line, "op 0 ", 5) == 0 && strstr(line, " WAIT ") != NULL);
        US_TEST_CHECK(n != 1u || strstr(line, " WAIT 100000 300000\n") != NULL);
        n++;
    }
    (void)fclose(f);
    US_TEST_CHECK(n == 2u);
}

// The dumps: each from the last frame drawn before its time (its scene time below it, the next one's at or past it),
// the first one late (from the session's first frame drawn); no pixels on the host.
static void check_dumps(const char *path) {
    FILE *f = fopen(path, "rb");
    US_TEST_CHECK(f != NULL);
    if (f == NULL) {
        return;
    }
    uint8_t head[SLICE_DUMP_HEAD];
    for (uint32_t k = 0; k < 4u; k++) {
        const bool got = fread(head, 1, sizeof head, f) == sizeof head;
        US_TEST_CHECK(got && memcmp(head, "USDP", 4) == 0);
        if (!got) {
            break;
        }
        const uint64_t t = get32(head + 8) | (uint64_t)get32(head + 12) << 32u;
        US_TEST_CHECK(get32(head + 4) == 7u + k && get32(head + 20) == 0u);
        US_TEST_CHECK(k == 0u ? t > k_at[0] : (t < k_at[k] && t + US_VM_VBLANK_US >= k_at[k]));
    }
    (void)fclose(f);
}

// The driver on a synthetic unit of three waits, its plan ending the run once the second has ended.
static void check_driver(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_WAIT, 200, 0);
    OP(US_OP_WAIT, 300, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    char out[256];
    US_TEST_CHECK(us_test_tmpdir(out, sizeof out, "slice"));
    char dir[260];
    us_test_join(dir, sizeof dir, out, "/");
    char path[300];
    us_test_join(path, sizeof path, out, "/plan.txt");
    US_TEST_CHECK(write_plan(path));
    US_TEST_CHECK(sl_start(path, dir, false));
    const us_err_t err = host_run(s_pkg_dir);
    sl_finish(err);
    US_TEST_CHECK(err == US_OK && s_sl.done && s_sl.dumped == 4u && s_sl.late == 1u);
    us_test_join(path, sizeof path, out, "/trace.txt");
    check_trace(path);
    us_test_join(path, sizeof path, out, "/dumps.bin");
    check_dumps(path);
    US_TEST_CHECK(strstr(s_sl.out, "slice.dumps=4\n") != NULL && strstr(s_sl.out, "slice.stop=reached\n") != NULL);
    US_TEST_CHECK(strstr(s_sl.out, "slice.error=US_OK\n") != NULL && strstr(s_sl.out, "slice.done=1\n") != NULL);
}

// The oracle's auto mode is on from the session's start (the host run's, T-HOSTRUN's twin: INV-SCR-4), though the
// input hook is asked from the boot's first frames on, before the title starts the session.
static void check_auto(void) {
    s_words = 0;
    const uint32_t sys_auto = (uint32_t)US_VAL_KIND_SYS << 28u | (uint32_t)US_SYS_VAL_AUTO; // the value word
    OP(US_OP_JUMP_IF, sys_auto, US_CMP_EQ, 0u, 4u); // words 0-4: auto mode off: to word 9 (4 after the next op)
    OP(US_OP_WAIT, 100, 0);                         // words 5-7
    emit(US_OP_END, NULL, 0);                       // word 8
    OP(US_OP_WAIT, 200, 0);                         // word 9
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    char out[256];
    US_TEST_CHECK(us_test_tmpdir(out, sizeof out, "slice"));
    char dir[260];
    us_test_join(dir, sizeof dir, out, "/");
    char path[300];
    us_test_join(path, sizeof path, out, "/plan.txt");
    FILE *f = fopen(path, "w");
    US_TEST_CHECK(f != NULL && fputs("root 0\nstop WAIT 1\n", f) >= 0);
    US_TEST_CHECK(f != NULL && fclose(f) == 0);
    US_TEST_CHECK(sl_start(path, dir, false));
    const us_err_t err = host_run(s_pkg_dir);
    sl_finish(err);
    US_TEST_CHECK(err == US_OK && s_sl.done);
    us_test_join(path, sizeof path, out, "/trace.txt");
    f = fopen(path, "r");
    char line[128] = {0};
    bool waited = false;
    while (f != NULL && fgets(line, sizeof line, f) != NULL) {
        waited = waited || strstr(line, " WAIT 0 100000\n") != NULL; // the auto mode's way
    }
    US_TEST_CHECK(f != NULL && fclose(f) == 0);
    US_TEST_CHECK(waited);
}

// Writes `text` into the plan file `path`.
static bool write_text(const char *path, const char *text) {
    FILE *f = fopen(path, "w");
    if (f == NULL) {
        return false;
    }
    const bool ok = fputs(text, f) >= 0;
    return fclose(f) == 0 && ok;
}

// The op lines of the trace in `path` that hold `what` (a name and its times, " WAIT 0 200000\n"): their count.
static uint32_t trace_has(const char *path, const char *what) {
    FILE *f = fopen(path, "r");
    char line[128];
    uint32_t n = 0;
    while (f != NULL && fgets(line, sizeof line, f) != NULL) {
        n += strncmp(line, "op ", 3) == 0 && strstr(line, what) != NULL ? 1u : 0u;
    }
    if (f != NULL) {
        (void)fclose(f);
    }
    return n;
}

// The plan's state (test_play.c's planned host run, tools/wholegame.py): a work word the session's start clears is
// stored after the start, before the first step, so the branch on it takes the stored value's way (the 200 ms WAIT,
// not the 100 ms one of a cleared word); and the plan's frames end a session that runs on longer.
static void check_plan(void) {
    s_words = 0;
    const uint32_t lwork3 = (uint32_t)US_VAL_KIND_LWORK << 28u | 3u; // a `var` word
    OP(US_OP_JUMP_IF, lwork3, US_CMP_EQ, 0u, 4u); // words 0-4: the word cleared: to word 9 (4 after the next op)
    OP(US_OP_WAIT, 200, 0);                       // words 5-7
    emit(US_OP_END, NULL, 0);                     // word 8
    OP(US_OP_WAIT, 100, 0);                       // word 9
    OP(US_OP_WAIT, 60000, 0);                     // a minute: the plan's frames end it
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    char out[256];
    US_TEST_CHECK(us_test_tmpdir(out, sizeof out, "slice"));
    char dir[260];
    us_test_join(dir, sizeof dir, out, "/");
    char plan[300];
    us_test_join(plan, sizeof plan, out, "/plan.txt");
    char trace[300];
    us_test_join(trace, sizeof trace, out, "/trace.txt");
    char text[96];
    size_t n = 0;
    sl_cat(text, sizeof text, &n, "root 0\nvar ");
    sl_cat_u(text, sizeof text, &n, lwork3);
    sl_cat(text, sizeof text, &n, " 5\nframes 0\n");
    US_TEST_CHECK(write_text(plan, text));
    US_TEST_CHECK(sl_start(plan, dir, false));
    const us_err_t err = host_run(s_pkg_dir);
    sl_finish(err);
    US_TEST_CHECK(err == US_OK && strstr(s_sl.out, "slice.plan=pass\n") != NULL);
    US_TEST_CHECK(trace_has(trace, " WAIT 0 200000\n") == 1u); // the stored word's way
    US_TEST_CHECK(trace_has(trace, " WAIT 0 100000\n") == 0u);
    US_TEST_CHECK(strstr(s_sl.out, "slice.frames_out=0\n") != NULL);
}

// The plan's frames end the session (the cleared word's way: its 100 ms WAIT, then a minute's), counted from its
// start; the results say so.
static void check_plan_frames(void) {
    s_words = 0;
    const uint32_t lwork3 = (uint32_t)US_VAL_KIND_LWORK << 28u | 3u;
    OP(US_OP_JUMP_IF, lwork3, US_CMP_EQ, 0u, 4u);
    OP(US_OP_WAIT, 200, 0);
    emit(US_OP_END, NULL, 0);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_WAIT, 60000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    char out[256];
    US_TEST_CHECK(us_test_tmpdir(out, sizeof out, "slice"));
    char dir[260];
    us_test_join(dir, sizeof dir, out, "/");
    char plan[300];
    us_test_join(plan, sizeof plan, out, "/plan.txt");
    char trace[300];
    us_test_join(trace, sizeof trace, out, "/trace.txt");
    US_TEST_CHECK(write_text(plan, "root 0\nframes 30\n"));
    US_TEST_CHECK(sl_start(plan, dir, false));
    const us_err_t err = host_run(s_pkg_dir);
    sl_finish(err);
    US_TEST_CHECK(err == US_OK);
    US_TEST_CHECK(trace_has(trace, " WAIT 0 100000\n") == 1u && trace_has(trace, " WAIT 100000 60100000\n") == 0u);
    US_TEST_CHECK(strstr(s_sl.out, "slice.frames_out=1\n") != NULL);
}

// The GE's switch as the whole game's EBOOT gives it (ge_off.c): each change and the scene time of the frame it is for.
static struct {
    uint64_t at[16];
    bool on[16];
    uint32_t n;
} s_ge;

static void ge_switch(bool on) {
    if (s_ge.n < 16u) {
        s_ge.at[s_ge.n] = us_play_scene_time(&us_app_self()->play) + US_VM_VBLANK_US;
        s_ge.on[s_ge.n++] = on;
    }
}

// The plan's GE windows (`ge_lead`): with a GE switch the session's frames are drawn by the GE only within the lead
// before each dump (from the frame shown at the dump's time less the lead to the dump's own frame), off before the
// first and between them; without `ge_lead` the switch is off for the whole session.
static void check_ge_windows(void) {
    s_words = 0;
    OP(US_OP_WAIT, 1000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    char out[256];
    US_TEST_CHECK(us_test_tmpdir(out, sizeof out, "slice"));
    char dir[260];
    us_test_join(dir, sizeof dir, out, "/");
    char plan[300];
    us_test_join(plan, sizeof plan, out, "/plan.txt");
    US_TEST_CHECK(write_text(plan, "root 0\nge_lead 50000\ndump 250000 1\ndump 600000 2\n"));
    US_TEST_CHECK(sl_start(plan, dir, false));
    s_ge.n = 0;
    s_sl.ge = ge_switch;
    const us_err_t err = host_run(s_pkg_dir);
    sl_finish(err);
    US_TEST_CHECK(err == US_OK && s_sl.dumped == 2u && s_ge.n == 5u);
    const uint64_t v = US_VM_VBLANK_US;
    US_TEST_CHECK(!s_ge.on[0] && s_ge.at[0] <= 2u * v);                              // off from the session's start
    US_TEST_CHECK(s_ge.on[1] && s_ge.at[1] >= 200000u && s_ge.at[1] < 200000u + v);  // on: the first lead
    US_TEST_CHECK(!s_ge.on[2] && s_ge.at[2] > 250000u && s_ge.at[2] <= 250000u + v); // off past the dump
    US_TEST_CHECK(s_ge.on[3] && s_ge.at[3] >= 550000u && s_ge.at[3] < 550000u + v);
    US_TEST_CHECK(!s_ge.on[4] && s_ge.at[4] > 600000u && s_ge.at[4] <= 600000u + v);
}

// Without windows the switch turns the GE off at the session's start and leaves it off.
static void check_ge_off(void) {
    s_words = 0;
    OP(US_OP_WAIT, 300, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    char out[256];
    US_TEST_CHECK(us_test_tmpdir(out, sizeof out, "slice"));
    char dir[260];
    us_test_join(dir, sizeof dir, out, "/");
    char plan[300];
    us_test_join(plan, sizeof plan, out, "/plan.txt");
    US_TEST_CHECK(write_text(plan, "root 0\n"));
    US_TEST_CHECK(sl_start(plan, dir, false));
    s_ge.n = 0;
    s_sl.ge = ge_switch;
    const us_err_t err = host_run(s_pkg_dir);
    sl_finish(err);
    US_TEST_CHECK(err == US_OK && s_ge.n == 1u && !s_ge.on[0]);
}

// The dumps' motion word (T-PIX's shake and quake exclusions): none on a still scene; bit 1 while a shake runs on a
// shown object, gone once it has settled; bit 0 while the screen quake runs.
static void check_motion(void) {
    static us_scene_t sc;
    US_TEST_CHECK(us_scene_init(&sc, NULL, 0) == US_OK);
    us_op_t set = {.code = US_OP_OBJ_SET};
    set.u.obj_set = (us_op_obj_set_t){.obj = 3, .asset = 5, .scale = 1u << 16u, .opacity = 256, .key = 0x203};
    US_TEST_CHECK(us_scene_apply(&sc, &set, 0, false, NULL) == US_OK && sl_motion(&sc) == 0u);
    us_op_t shake = {.code = US_OP_SHAKE};
    shake.u.shake =
        (us_op_shake_t){.target = 3, .amplitude = 10, .segment = 2, .tick = 10, .count = 2, .unit = 16, .seed = 1};
    US_TEST_CHECK(us_scene_apply(&sc, &shake, 0, false, NULL) == US_OK && sl_motion(&sc) == 2u);
    US_TEST_CHECK(us_scene_advance(&sc, 1000000u) == US_OK && sl_motion(&sc) == 0u); // its two segments are over
    us_op_t quake = {.code = US_OP_QUAKE};
    quake.u.quake = (us_op_quake_t){.pattern = US_QUAKE_HORIZONTAL,
                                    .amplitude = 4u * 4096u,
                                    .frames = 4,
                                    .cycles = 1,
                                    .step = 10,
                                    .unit = 16,
                                    .seed = 7};
    US_TEST_CHECK(us_scene_apply(&sc, &quake, 1000000u, false, NULL) == US_OK && sl_motion(&sc) == 1u);
}

// The dumps' change bit (T-PIX's mid-transition frames): none on a still scene; set while an object's fade runs and
// gone at its end; not for a shake, which ends at no fixed time (the motion word's), nor for a still object beside it.
static void check_changing(void) {
    static us_scene_t sc;
    US_TEST_CHECK(us_scene_init(&sc, NULL, 0) == US_OK);
    us_op_t set = {.code = US_OP_OBJ_SET};
    set.u.obj_set = (us_op_obj_set_t){.obj = 3, .asset = 5, .scale = 1u << 16u, .opacity = 256, .key = 0x203};
    US_TEST_CHECK(us_scene_apply(&sc, &set, 0, false, NULL) == US_OK && !sl_changing(&sc, 0));
    set.u.obj_set.obj = 4;
    set.u.obj_set.fade = 100; // 100 ms
    US_TEST_CHECK(us_scene_apply(&sc, &set, 0, false, NULL) == US_OK);
    US_TEST_CHECK(us_scene_advance(&sc, 50000u) == US_OK && sl_changing(&sc, 50000u));
    US_TEST_CHECK(us_scene_advance(&sc, 100000u) == US_OK && !sl_changing(&sc, 100000u));
    us_op_t shake = {.code = US_OP_SHAKE};
    shake.u.shake =
        (us_op_shake_t){.target = 3, .amplitude = 10, .segment = 2, .tick = 10, .count = 0, .unit = 16, .seed = 1};
    US_TEST_CHECK(us_scene_apply(&sc, &shake, 100000u, false, NULL) == US_OK && sl_motion(&sc) == 2u);
    US_TEST_CHECK(!sl_changing(&sc, 100000u));
}

// What the dumps record as excluded by name at a snapshot's frame: the motion word's bits, bit 2 the luminance filter
// (not another filter kind), bit 3 the diffusion.
static void check_excluded(void) {
    static us_scene_t sc;
    US_TEST_CHECK(us_scene_init(&sc, NULL, 0) == US_OK && sl_excluded(&sc) == 0u);
    us_op_t filter = {.code = US_OP_FILTER};
    filter.u.filter = (us_op_filter_t){.kind = US_FILTER_BLEND, .strength = 128};
    US_TEST_CHECK(us_scene_apply(&sc, &filter, 0, false, NULL) == US_OK && sl_excluded(&sc) == 0u);
    filter.u.filter.kind = US_FILTER_LUMA;
    US_TEST_CHECK(us_scene_apply(&sc, &filter, 0, false, NULL) == US_OK && sl_excluded(&sc) == 4u);
    us_op_t diffuse = {.code = US_OP_DIFFUSE};
    diffuse.u.diffuse = (us_op_diffuse_t){.level = 256, .strength = 128};
    US_TEST_CHECK(us_scene_apply(&sc, &diffuse, 0, false, NULL) == US_OK && sl_excluded(&sc) == 12u);
}

int main(int argc, char **argv) {
    if (argc == 5 && strcmp(argv[1], "run") == 0) {
        char dir[US_APP_PATH_BYTES];
        us_test_join(dir, sizeof dir, argv[4], "/");
        if (!sl_start(argv[3], dir, false)) {
            (void)printf("slice: the plan or the outputs' folder cannot be opened\n");
            return 3;
        }
        const us_err_t err = host_run(argv[2]);
        sl_finish(err);
        (void)printf("%s", s_sl.out);
        return err == US_OK && us_app_stats().error == US_OK ? 0 : 1;
    }
    child(check_driver, "driver");
    child(check_auto, "auto mode from the start");
    child(check_plan, "the plan's state stored after the start");
    child(check_plan_frames, "the plan's frames");
    child(check_ge_windows, "the GE's windows before the dumps");
    child(check_ge_off, "the GE off for a session without windows");
    check_motion();
    check_changing();
    check_excluded();
    return us_test_result("test_slice");
}
