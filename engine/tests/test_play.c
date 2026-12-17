// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of play (C-TEST-1; synthetic data only, G-DATA-1). Without arguments: the checks of test_play_units.c's
// hand-assembled packages. `hostrun <dir> <root unit> <auto|skip|normal> <pump every> [<save at>]`: T-HOSTRUN's
// runtime side, driven by converter/tests/test_play_hostrun.py (and on the converter's real package, outside the gate,
// by tools/slice.py, whose <save at> `menu` ends the run once the first MENU has ended: the opening's cut returns to
// the title's menu, and by tools/wholegame.py, whose <save at> `plan <file>` gives the session's entry state, its
// answers and its frames: s_plan): boots the package the converter wrote into <dir>, runs
// the root unit to its end in the mode named (the player confirming as soon as the session waits for it, in `click`
// at every frame; a choice taking its first option; `read`: skip held with skip unread off, released for the frame
// of each confirm, as a player presses it anew after skip-read stopped at a line; the modes switched and pressed at
// given frames of us_test_modes.h, the skip check's keys among them), the loader reading every <pump every> frames
// (residency stalls, T-STALL), and prints every op as it ends (`op <unit> <word> <name> <start us> <end us>`; after a
// captured resumable op its capture's CRC32, `cap <crc>`, and after a MSG the window's text, `text ...`) and the state
// at every CHOICE and at the end (`state ...`: the variables but a clock read's, each object's committed picture and
// sort key, the music channels; T-SKIP-EQ); after each op whose start took a capture its outcome (`capture <ok>
// <position> <scene> <info> <error>`: the sections' bytes against US_PLAY_CAPTURE_BYTES, ruling LR-54), after each MSG
// the shown page's glyphs against its text area and its name plate's against the plate's (`page <unit> <page> <style>
// <glyphs> <outside> <px> <plate outside> <plate px>`: the glyph sprites text draws for each that leave its area, and
// by how many pixels at most), each residency stall's first frame (`stall ...`, below), each frame diag counted one or
// a clip miss in
// (`counted ...`, `miss ...`), the minified layers' count of the drawn frames where it changes (`minified ...`), and
// at the end diag's stall counters (`counters <stalls> <clip misses>`). Its frames
// are drawn by render as the product's (drawn_frame, ruling LR-87): a PRELOAD's pin ends where the draw ends it, a
// picture not resident at its draw is the draw's residency stall and holds the clocks. With <save at>
// (T-SAVE-RT, converter/tests/test_play_save.py): at the frame where the session first waits in the <save at>-th
// captured resumable op it quick-saves and saves the system data on dlg's in-memory card (`saved <n>`), boots
// everything anew but the card, loads the system data, starts a fresh session, quick-loads into it and runs on (`loaded
// <shift>`: the line's voice's restart). With `<save at> <dir B> <root B> <load at>` after the save it boots the
// package in <dir B> instead (`booted`), runs its root B and at the <load at>-th captured op quick-loads the save into
// that running session, which a load's prepare refuses (`refused <error>`, ruling LR-35) or applies (`applied`, then
// `loaded` once resumed), and runs on. Around a load it prints the backlog
// (`backlog saved` before the save, `backlog loaded` once the resumed session's backlog entries, keys only, have been
// found again in their units' blocks as the backlog view finds them: text.md section 6, ruling LR-35), and at the end
// of every run (`backlog end`: its last field the entries' voices alone, which a load's page rebuild keeps by giving
// the open line the voices its messages took). With `choice`
// for <save at> it runs to the end, goes back to the last choice (`choice <error>`: save's in-RAM record, taken by play
// at the last CHOICE's start) and runs on from there. A load request runs over frames, the loader reading as the frames
// do.

#include <stdlib.h>

#include "base/base.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "dlg/host/dlg_host.h"
#include "play/play_int.h"
#include "save/save.h"
#include "us_test_hostplan.h"
#include "us_test_modes.h"
#include "us_test_play.h"

// A host run's frames at most: the real package's opening plays for hours of virtual time (T-HOSTRUN on the real data).
#define HOSTRUN_FRAMES (60u * 60u * 60u * 24u)

static US_ALIGNED(64) uint8_t s_save_region[US_BUDGET_SAVE_BYTES];

// The glyph sprites of records [from, to) of the shown page drawn at the area's origin that leave the area box
// (x0, y0, x1, y1): their count, and the most pixels any of them reaches beyond it into *px.
static uint32_t outside(const us_text_t *t, uint32_t from, uint32_t to, const int32_t box[4], uint32_t *px) {
    us_text_frame_t f;
    us_text_glyphs_frame(t, t->shown + from, to - from, box[0], box[1], US_SCENE_LEVEL_FULL, &f);
    us_text_sprite_t sp;
    uint32_t n = 0;
    while (us_text_sprite_next(t, &f, &sp)) {
        if (f.pass != 1u) { // the shadows: only the glyphs are laid out in the area
            continue;
        }
        const int32_t over[4] = {box[0] - sp.r.x0, box[1] - sp.r.y0, sp.r.x1 - box[2], sp.r.y1 - box[3]};
        bool out = false;
        for (uint32_t i = 0; i < 4u; i++) {
            if (over[i] > 0) {
                out = true;
                *px = (uint32_t)over[i] > *px ? (uint32_t)over[i] : *px;
            }
        }
        n += out ? 1u : 0u;
    }
    return n;
}

// The shown page's glyphs against its style's text area and its name plate's against the plate's
// (spec/modules.toml runtime.text.params window; INV-CONV-3 on the runtime's own draw).
static void page_check(uint32_t unit) {
    const us_text_t *t = &s_pt_play.text;
    if (t->has_page == 0u) {
        return;
    }
    const bool nvl = t->shown_style == (uint8_t)US_WINDOW_NVL; // the page's window style (bytecode WINDOW)
    const int32_t x = (int32_t)(nvl ? US_BUDGET_TEXT_WINDOW_NVL_TEXT_X : US_BUDGET_TEXT_WINDOW_ADV_TEXT_X);
    const int32_t y = (int32_t)(nvl ? US_BUDGET_TEXT_WINDOW_NVL_TEXT_Y : US_BUDGET_TEXT_WINDOW_ADV_TEXT_Y);
    const int32_t w = (int32_t)(nvl ? US_BUDGET_TEXT_WINDOW_NVL_TEXT_W : US_BUDGET_TEXT_WINDOW_ADV_TEXT_W);
    const int32_t h = (int32_t)(nvl ? US_BUDGET_TEXT_WINDOW_NVL_TEXT_H : US_BUDGET_TEXT_WINDOW_ADV_TEXT_H);
    const int32_t page[4] = {x, y, x + w, y + h};
    const int32_t px0 = (int32_t)US_BUDGET_TEXT_WINDOW_NAMEPLATE_TEXT_X;
    const int32_t py0 = (int32_t)US_BUDGET_TEXT_WINDOW_NAMEPLATE_TEXT_Y;
    const int32_t plate[4] = {px0, py0, px0 + (int32_t)US_BUDGET_TEXT_WINDOW_NAMEPLATE_TEXT_W,
                              py0 + (int32_t)US_BUDGET_TEXT_WINDOW_NAMEPLATE_TEXT_H};
    uint32_t px = 0;
    const uint32_t n = outside(t, 0u, t->shown_glyphs, page, &px);
    uint32_t plate_px = 0;
    const uint32_t plate_n = outside(t, t->shown_glyphs, t->shown_glyphs + t->shown_plate, plate, &plate_px);
    (void)printf("page %" PRIu32 " %" PRIu32 " %u %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 "\n", unit,
                 t->shown_page, (unsigned)t->shown_style, t->shown_glyphs + t->shown_plate, n, px, plate_n, plate_px);
}

static struct {
    uint32_t taken; // the captures reported so far
    bool menu;      // the run ends once the first MENU has ended
    bool stopped;   // ... it has
} s_hr;

static void trace(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx;
    pt_clock_reached(op);
    md_op_done(); // the held reading's op count (us_test_modes.h `h`)
    const us_play_t *p = &s_pt_play;
    (void)printf("op %" PRIu32 " %" PRIu32 " %s %" PRIu64 " %" PRIu64 "\n", unit, pc, us_ops_name((uint32_t)op->code),
                 start_us, end_us);
    if (p->cap.taken != s_hr.taken) { // this op's start took a capture (LR-54)
        s_hr.taken = p->cap.taken;
        (void)printf("capture %u %" PRIu32 " %" PRIu32 " %" PRIu32 " %s\n", (unsigned)p->cap.ok, p->cap.len[0],
                     p->cap.len[1], p->cap.len[2], us_err_name(p->cap.err));
    }
    if (op->code == US_OP_MSG) {
        page_check(unit);
    }

    s_hr.stopped = s_hr.stopped || (s_hr.menu && op->code == US_OP_MENU);
    if (op->code == US_OP_CHOICE) {
        print_state("choice");
    }
    if (p->cap.ok) { // the state a save taken in this op stores (INV-SCR-3's digest)
        uint32_t crc = 0;
        for (uint32_t part = 0; part < 3u; part++) {
            crc = us_base_crc32(crc, p->cap.buf + p->cap.at[part], p->cap.len[part]);
        }
        (void)printf("cap %08" PRIx32 " %" PRIu32 " %" PRIu32 " %" PRIu32 "\n", crc, p->cap.len[0], p->cap.len[1],
                     p->cap.len[2]);
    }
    if (op->code == US_OP_MSG || p->cap.ok) { // the window's text after each message and each captured op
        const us_text_t *t = &p->text;
        (void)printf("text %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 "\n", (uint32_t)t->has_page,
                     t->shown_page, t->revealed, t->hidden, (uint32_t)t->plate_on);
    }
}

// A failed assertion names its place (the trace before it is flushed first).
static void panic(const us_panic_t *pn) {
    (void)fflush(stdout);
    (void)printf("panic %s:%" PRIu32 " %s\n", pn->file, pn->line, us_err_name(pn->err));
    (void)fflush(stdout);
}

// ---- T-SAVE-RT: a save at the n-th captured resumable op, a fresh boot, a load --------------------------------------

static struct {
    const char *dir;
    uint32_t root;
    const char *dir_b; // the package a save is loaded into while its session runs (NULL: a fresh session's load)
    uint32_t root_b;
    uint32_t load_at;
    uint32_t pump;
    us_play_config_t config;
    uint32_t captures; // the resumable ops whose wait a frame met with a capture
    bool resuming;     // a load's resume runs
    uint32_t unit;     // the last one's
    uint32_t pc;
    uint64_t start;
    bool planned; // the session runs a plan (s_plan)
} s_rt;

static const us_play_hooks_t HOOKS = {.trace = trace};
static const us_play_hooks_t PLAN_HOOKS = {.trace = trace, .choice_take = plan_answer}; // a planned session's

// Boots save over a fresh arena (dlg's card kept) and registers the session's sections.
static bool boot_save(void) {
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_save_region, sizeof s_save_region);
    if (us_save_init(&a) != US_OK) {
        return false;
    }
    us_play_save_register(&s_pt_play);
    return true;
}

// Runs a save request to its end, a frame at a time (the loader reading every <pump every> frames, as the frames do;
// the session holds meanwhile): its error.
static us_err_t save_run(us_save_op_t op) {
    static const us_save_meta_t META = {.title = "t", .subtitle = "s", .detail = "d", .play_ms = 0, .icon = false};
    const bool save = op == US_SAVE_SYSTEM_SAVE || op == US_SAVE_QUICK_SAVE;
    us_save_start(op, save ? &META : NULL);
    us_save_outcome_t out = {.err = US_E_ASSERT};
    for (uint32_t n = 0; n < 1000u; n++) {
        if (n % s_pt_pump_every == 0u) {
            pt_pump();
        }
        if (!us_save_update(&out)) {
            break;
        }
    }
    return out.err;
}

// Boots the package in `dir`, starts its session at `root`; with `load` the card's system data first and the quick
// save into the fresh session.
static bool session_of(const char *dir, uint32_t root, bool load) {
    if (!pt_boot(dir, s_rt.planned ? &PLAN_HOOKS : &HOOKS) || !boot_save() || !render_boot()) {
        (void)printf("hostrun: the package does not boot (%s)\n", s_pt_why);
        return false;
    }
    s_pt_pump_every = s_rt.pump;
    us_err_t err = load ? save_run(US_SAVE_SYSTEM_LOAD) : US_OK;
    err = err == US_OK ? us_play_start(&s_pt_play, root, 1u, &s_rt.config) : err;
    err = err == US_OK && load ? save_run(US_SAVE_QUICK_LOAD) : err;
    if (err != US_OK) {
        (void)printf("hostrun: the session does not start (%s)\n", us_err_name(err));
    }
    return err == US_OK;
}

static bool session(bool load) {
    return session_of(s_rt.dir, s_rt.root, load);
}

// Prints the backlog (`backlog <when> <entries> <crc> <voices>`): each entry's keys, voices, style and records, oldest
// first; then the entries' site keys and voices alone.
static void print_backlog(const char *when) {
    const us_text_t *t = &s_pt_play.text;
    const uint32_t n = us_text_backlog_count(t);
    uint32_t crc = 0;
    uint32_t voices = 0;
    for (uint32_t back = n; back-- > 0u;) {
        us_text_entry_t e;
        (void)us_text_backlog_entry(t, back, &e);
        const uint32_t head[7] = {(uint32_t)e.site.file,           e.site.src, e.site.kind, e.voices, e.plate, e.glyphs,
                                  (uint32_t)e.style << 8u | e.lang};
        crc = us_base_crc32(crc, (const uint8_t *)head, sizeof head);
        const uint32_t site[3] = {(uint32_t)e.site.file, e.site.src, e.voices};
        voices = us_base_crc32(voices, (const uint8_t *)site, sizeof site);
        for (uint32_t k = 0; k < e.voices; k++) {
            const us_text_voice_t v = us_text_backlog_voice(t, &e, k);
            const uint32_t voice[3] = {(uint32_t)v.key, (uint32_t)(v.key >> 32u), v.id};
            crc = us_base_crc32(crc, (const uint8_t *)voice, sizeof voice);
            voices = us_base_crc32(voices, (const uint8_t *)voice, sizeof voice);
        }
        for (uint32_t k = 0; k < (uint32_t)e.plate + e.glyphs; k++) {
            const us_text_glyph_t g = us_text_backlog_glyph(t, &e, k);
            crc = us_base_crc32(crc, (const uint8_t *)&g, sizeof g);
        }
    }
    (void)printf("backlog %s %" PRIu32 " %08" PRIx32 " %08" PRIx32 "\n", when, n, crc, voices);
}

// Finds a loaded backlog's entries again, a frame at a time as the backlog view's frames do (the session held).
static us_err_t backlog_run(void) {
    bool done = false;
    us_err_t err = US_OK;
    for (uint32_t n = 0; err == US_OK && !done && n < 1000u; n++) {
        if (n % s_pt_pump_every == 0u) {
            pt_pump();
        }
        err = us_play_backlog_step(&s_pt_play, &done);
    }
    return err == US_OK && !done ? US_E_WATCHDOG : err;
}

// Whether the session waits in a resumable op not met before, with its capture: the n-th is counted.
static bool new_capture(void) {
    const us_vm_t *vm = &s_pt_play.vm;
    if (!us_play_save_allowed(&s_pt_play) ||
        (vm->op_unit == s_rt.unit && vm->op_pc == s_rt.pc && vm->op_start_us == s_rt.start)) {
        return false;
    }
    s_rt.unit = vm->op_unit;
    s_rt.pc = vm->op_pc;
    s_rt.start = vm->op_start_us;
    s_rt.captures++;
    return true;
}

// The save at the capture met: quick save and system data, then a fresh boot of the same package (its session loads
// the save) or of the other package (its session runs from its start, its captures counted anew, its load at
// `*load_at`). Its error.
static us_err_t save_here(uint32_t save_at, uint32_t *load_at) {
    print_backlog("saved");
    us_err_t err = save_run(US_SAVE_QUICK_SAVE);
    err = err == US_OK ? save_run(US_SAVE_SYSTEM_SAVE) : err;
    (void)printf("saved %" PRIu32 " %s\n", save_at, us_err_name(err));
    const bool other = s_rt.dir_b != NULL;
    if (err != US_OK || !(other ? session_of(s_rt.dir_b, s_rt.root_b, false) : session(true))) {
        return err != US_OK ? err : US_E_SAVE_FAILED;
    }
    s_rt.resuming = !other;
    if (other) {
        (void)printf("booted\n");
        s_rt.captures = 0;
        s_rt.unit = UINT32_MAX;
        *load_at = s_rt.load_at;
    }
    return US_OK;
}

// A load into the running session: refused (it runs on), or applied (it resumes). A refusal is no error.
static us_err_t load_here(void) {
    const us_err_t err = save_run(US_SAVE_QUICK_LOAD);
    (void)printf("%s %s\n", err == US_OK ? "applied" : "refused", us_err_name(err));
    s_rt.resuming = err == US_OK;
    return err == US_E_SAVE_REVISION ? US_OK : err;
}

// The resume after a load has ended: its line's voice restart, the levels the restore found in place (the load's
// prepare read them), the scene's pair table against the running block's (the prepare forgot it), and the backlog
// found again as the backlog view finds it (the player opens it at once).
static us_err_t resumed(void) {
    s_rt.resuming = false;
    uint32_t bytes = 0;
    const uint8_t *b = us_vm_block(&s_pt_play.vm, &bytes);
    us_unit_block_t head = {0};
    if (b != NULL && bytes >= sizeof(us_unit_block_t)) {
        us_unit_block_read(b, &head);
    }
    (void)printf("loaded %" PRId64 " %" PRIu32 " %" PRIu32 " %" PRIu32 "\n", s_pt_play.cap.shift, s_pt_play.vm.rs.ready,
                 s_pt_play.scene.pair_count, head.pairs);
    const us_err_t err = backlog_run();
    print_backlog("loaded");
    return err;
}

// Runs the session to its end with `in`, its frames drawn as the product's (drawn_frame), saving and loading at the
// `save_at`-th capture (0: none).
static us_err_t run_saving(us_play_input_t in, uint32_t save_at) {
    const bool read = in.skip && !s_rt.config.skip_unread;
    s_pt_ask = md_input(&s_pt_play, s_pt_frame, &in);
    us_err_t err = drawn_frame(in);
    const bool toggle = in.auto_toggle;
    in.auto_toggle = false;
    uint32_t load_at = 0; // the other package's session: the capture its load is tried at
    for (uint32_t f = 0; err == US_OK && f < plan_frames(HOSTRUN_FRAMES) && !us_play_ended(&s_pt_play) && !s_hr.stopped;
         f++) {
        in.skip = read ? !us_play_awaits_input(&s_pt_play) : in.skip;
        const bool met = new_capture();
        if (save_at != 0u && met && s_rt.captures == save_at) {
            err = save_here(save_at, &load_at);
            if (err != US_OK) {
                return err;
            }
            in.auto_toggle = toggle; // the player's auto mode, switched on again
            save_at = 0;
        } else if (load_at != 0u && met && s_rt.captures == load_at) {
            err = load_here();
            load_at = 0;
        }
        s_pt_ask = md_input(&s_pt_play, s_pt_frame, &in);
        err = err == US_OK ? drawn_frame(in) : err;
        turn_report();
        stall_report();
        counter_report();
        in.auto_toggle = false;
        if (err == US_OK && s_rt.resuming && s_pt_play.cap.staged == 0u) {
            err = resumed();
        }
    }
    return err != US_OK || us_play_ended(&s_pt_play) || s_hr.stopped ? err : US_E_WATCHDOG;
}

static int hostrun(int argc, char **argv) {
    us_panic_set_hook(panic);
    us_dlg_host_reset();
    s_rt.dir = argv[2];
    s_rt.root = (uint32_t)strtoul(argv[3], NULL, 10);
    s_rt.config = (us_play_config_t){.auto_wait = US_BUDGET_PLAY_AUTO_WAIT_DEFAULT,
                                     .text_speed = US_BUDGET_PLAY_TEXT_SPEED_DEFAULT,
                                     .effects = true,
                                     .skip_unread = argv[4][0] != 'r'}; // the reference's forced skip: every line
    s_rt.pump = (uint32_t)strtoul(argv[5], NULL, 10);
    s_rt.pump = s_rt.pump == 0u ? 1u : s_rt.pump;
    s_rt.planned = argc == 8 && strcmp(argv[6], "plan") == 0;
    if (s_rt.planned && !plan_read(argv[7])) {
        (void)printf("hostrun: the plan does not read\n");
        return 1;
    }
    if (!session(false)) {
        return 1;
    }
    for (uint32_t i = 0; i < s_plan.var_count; i++) { // the state the session is entered with
        us_vm_store(&s_pt_play.vm, s_plan.var_words[i], s_plan.var_values[i]);
    }
    const char *mode = argv[4];
    (void)md_parse(mode); // a player's mode of us_test_modes.h
    us_play_input_t in = {
        .skip = mode[0] == 's' || mode[0] == 'r', .auto_toggle = mode[0] == 'a', .confirm = mode[0] == 'c'};
    const uint32_t save_at = argc >= 7 ? (uint32_t)strtoul(argv[6], NULL, 10) : 0u;
    s_hr.menu = argc == 7 && argv[6][0] == 'm';
    if (argc == 10) {
        s_rt.dir_b = argv[7];
        s_rt.root_b = (uint32_t)strtoul(argv[8], NULL, 10);
        s_rt.load_at = (uint32_t)strtoul(argv[9], NULL, 10);
    }
    us_err_t err = run_saving(in, save_at);
    if (err == US_OK && argc == 7 && argv[6][0] == 'c') { // back to the last choice, taken at its start
        print_state("end");
        err = save_run(US_SAVE_CHOICE_LOAD);
        (void)printf("choice %s\n", us_err_name(err));
        s_rt.resuming = err == US_OK;
        in.auto_toggle = false; // auto mode stays as it was (the player's, not the record's)
        err = err == US_OK ? run_saving(in, 0) : err;
    }
    print_state("end");
    print_backlog("end");
    if (s_rt.planned) {
        (void)printf("answers %" PRIu32 " %" PRIu32 "\n", s_plan.next, s_plan.answer_count);
    }
    (void)printf("counters %" PRIu32 " %" PRIu32 "\n", us_diag_counter(US_DIAG_STALLS),
                 us_diag_counter(US_DIAG_CLIP_MISSES));
    still_report(); // the still frames' runs and the proof of play's word (us_test_hostplan.h)
    // the packs' descriptors at the end, the reopens a read needed, the most descriptors open at once (resources.md
    // section 3: the firmware's limit, which the host port keeps)
    const us_io_stats_t io = us_io_stats();
    (void)printf("io %" PRIu32 " %" PRIu32 " %" PRIu32 "\n", io.descriptors, io.evictions, us_io_host_calls().open_max);
    (void)printf("captures %" PRIu32 "\nhostrun: %s\n", s_rt.captures, us_err_name(err));
    return err == US_OK ? 0 : 1;
}

// ---- the checks on hand-assembled packages
// ---------------------------------------------------------------------------

enum { CODE_MAX = 256 };

static uint32_t s_code[CODE_MAX];
static uint32_t s_words;
static uint64_t s_ends[64]; // each traced op's end, in op order
static uint32_t s_codes[64];
static uint32_t s_ops;

static void record(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx, (void)unit, (void)pc, (void)start_us;
    if (s_ops < 64u) {
        s_codes[s_ops] = (uint32_t)op->code;
        s_ends[s_ops++] = end_us;
    }
}

static void emit(uint32_t code, const uint32_t *operands, uint32_t n) {
    s_code[s_words++] = code | n << 8u;
    for (uint32_t i = 0; i < n; i++) {
        s_code[s_words++] = operands[i];
    }
}

#define OP(code, ...) emit((code), (const uint32_t[]){__VA_ARGS__}, (uint32_t)(sizeof((uint32_t[]){__VA_ARGS__}) / 4u))

// Writes a package of one unit (the code assembled so far) into a fresh folder and boots it (us_test_play.h).
static bool package(void) {
    const us_play_hooks_t hooks = {.trace = record};
    return pt_package(s_code, s_words, NULL, &hooks);
}

// Starts the session with screen effects `effects` and runs `frames` frames of input `in`.
static void run(bool effects, us_play_input_t in, uint32_t frames) {
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = effects};
    s_ops = 0;
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    for (uint32_t f = 0; f < frames && !us_play_ended(&s_pt_play); f++) {
        const us_err_t err = pt_frame(in, false);
        if (err != US_OK) {
            (void)printf("frame %" PRIu32 ": %s\n", f, us_err_name(err));
        }
        US_TEST_CHECK(err == US_OK);
    }
}

static uint64_t vblank(uint32_t k) {
    return (uint64_t)k * US_VM_VBLANK_US;
}

// INV-SCR-7: a visual op's time is zero exactly when skipping, or when the player can act, screen effects are off and
// MODE force_effects is off. FILTER's fade of 200 ms and its WAIT_FX: its time, or the vblank presenting its end state.
static void check_effect_gate(void) {
    const uint32_t filter = US_TARGET_FILTER;
    s_words = 0;
    OP(US_OP_FILTER, 0, 0x80FF0000u, 200, 200, 0);
    OP(US_OP_WAIT_FX, filter, 0);
    OP(US_OP_MODE, US_MODE_FORCE_EFFECTS, 1, 0);
    OP(US_OP_FILTER, 0, 0x80FF0000u, 100, 200, 0);
    OP(US_OP_WAIT_FX, filter, 0);
    OP(US_OP_MODE, US_MODE_PLAYER_CONTROL, 0, 0);
    OP(US_OP_MODE, US_MODE_FORCE_EFFECTS, 0, 0);
    OP(US_OP_FILTER, 0, 0x80FF0000u, 50, 200, 0);
    OP(US_OP_WAIT_FX, filter, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run(true, (us_play_input_t){0}, 200);
    US_TEST_CHECK(s_ops == 10u && s_ends[1] == 200000u && s_ends[4] == 400000u && s_ends[8] == 600000u);
    run(false, (us_play_input_t){0}, 200); // effects off: no time while the player can act, but force_effects
    US_TEST_CHECK(s_ops == 10u && s_ends[1] == vblank(1) && s_ends[4] == vblank(1) + 200000u);
    US_TEST_CHECK(s_ends[8] == s_ends[4] + 200000u); // the player cannot act: its time
    run(true, (us_play_input_t){.skip = true}, 200); // skipping: none, force_effects or not
    US_TEST_CHECK(s_ops == 10u && s_ends[1] == vblank(1) && s_ends[4] == vblank(2) && s_ends[8] == vblank(3));
}

// INV-SCR-8: input reaches the session only with player_control on and nothing blocking it (the auto toggle whatever
// player_control); a confirm during a wait that is not clickable is discarded.
static void check_input(void) {
    s_words = 0;
    OP(US_OP_WAIT, 500, US_WAIT_FLAGS_CLICKABLE);
    OP(US_OP_WAIT, 300, 0);
    emit(US_OP_WAIT_CLICK, NULL, 0);
    OP(US_OP_MODE, US_MODE_PLAYER_CONTROL, 0, 0);
    OP(US_OP_WAIT, 100, US_WAIT_FLAGS_CLICKABLE);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run(true, (us_play_input_t){.confirm = true}, 200);   // a confirm every frame
    US_TEST_CHECK(s_ops == 6u && s_ends[0] == vblank(1)); // the clickable WAIT: the input's vblank
    US_TEST_CHECK(s_ends[1] == s_ends[0] + 300000u);      // not clickable: its time
    US_TEST_CHECK(s_ends[2] > s_ends[1] && s_ends[2] <= s_ends[1] + vblank(1));
    US_TEST_CHECK(s_ends[4] == s_ends[3] + 100000u); // player_control off: the confirm does not reach it
    run(true, (us_play_input_t){.confirm = true, .blocked = true}, 120); // a menu is open: nothing reaches it
    US_TEST_CHECK(s_ops == 2u && s_ends[0] == 500000u && !us_play_ended(&s_pt_play));
    s_words = 0; // the auto toggle is the player's setting: it reaches the session while the script holds control
    OP(US_OP_MODE, US_MODE_PLAYER_CONTROL, 0, 0);
    OP(US_OP_WAIT, 1000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run(true, (us_play_input_t){0}, 10);
    US_TEST_CHECK(pt_frame((us_play_input_t){.auto_toggle = true}, false) == US_OK);
    US_TEST_CHECK(s_pt_play.auto_mode && "a toggle under player_control 0 is lost");
}

// INV-SCR-10 through play's step: a commit whose virtual start lies between two vblanks (40 ms, step 2) leaves its
// transition pending for the frame that step draws (the old state and the snapshot, render.md section 3.1), and the
// next step's advance applies it; its wait ends where it did.
static void check_commit_frame(void) {
    s_words = 0;
    OP(US_OP_WAIT, 40, 0);
    OP(US_OP_COMMIT_FADE, 300, 0, 0, 0, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run(true, (us_play_input_t){0}, 0);
    uint32_t ran = UINT32_MAX; // the step that runs the commit (the WAIT's end is its start)
    uint32_t due = UINT32_MAX; // the step whose frame takes the snapshot
    uint32_t used = UINT32_MAX;
    for (uint32_t f = 0; f < 40u && !us_play_ended(&s_pt_play); f++) {
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
        us_scene_transition_view_t v;
        us_scene_transition_view(&s_pt_play.scene, &v);
        ran = s_ops > 0u && ran == UINT32_MAX ? f : ran;
        due = v.snapshot_due && due == UINT32_MAX ? f : due;
        used = v.snapshot_used && used == UINT32_MAX ? f : used;
    }
    US_TEST_CHECK(ran < 40u && due == ran && used == ran + 1u);
    US_TEST_CHECK(s_ops == 3u && s_ends[0] == 40000u && s_ends[1] == 340000u);
}

// A resume whose VRAM did not survive the suspend (system.md section 3, branch 6B): a running transition jumps to its
// end (us_play_transition_finish) and stays ended; the session's timing runs on unchanged. (A pending transition lives
// from its op's step to the next step's advance; a resume between them finishes it the same way: tr_end applies it.)
static void check_transition_finish(void) {
    s_words = 0;
    OP(US_OP_COMMIT_FADE, 300, 0, 0, 0, 0);
    OP(US_OP_WAIT, 40, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run(true, (us_play_input_t){0}, 200);
    const uint64_t plain = s_ends[0];
    US_TEST_CHECK(s_ops == 3u && plain == 300000u);
    run(true, (us_play_input_t){0}, 5); // a few frames into its tween
    us_scene_transition_view_t v;
    us_scene_transition_view(&s_pt_play.scene, &v);
    US_TEST_CHECK(s_pt_play.scene.tr.state == 2u && v.kind == US_OP_COMMIT_FADE);
    US_TEST_CHECK(us_play_transition_finish(&s_pt_play) == US_OK);
    us_scene_transition_view(&s_pt_play.scene, &v);
    US_TEST_CHECK(s_pt_play.scene.tr.state == 0u && v.kind == 0u && v.progress == 0u);
    for (uint32_t f = 0; f < 200u && !us_play_ended(&s_pt_play); f++) {
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
        US_TEST_CHECK(s_pt_play.scene.tr.state == 0u); // it stays ended
    }
    US_TEST_CHECK(s_ops == 3u && s_ends[0] == plain);              // its wait ends where it would have
    US_TEST_CHECK(us_play_transition_finish(&s_pt_play) == US_OK); // none running: nothing
}

// The system record's seen section (ADR-0075): the revision set, the registry and seen_movie written and read back,
// a check changing nothing; a record of another revision set resets the registries with the one-time notice.
static void check_seen_section(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    us_play_t *p = &s_pt_play;
    p->seen_movie = 0x8000000000000005ull;
    uint8_t rec[256];
    us_serial_t w;
    us_serial_writer(&w, rec, sizeof rec);
    US_TEST_CHECK(us_play_seen_write(p, &w) == US_OK);
    p->seen_movie = 0;
    us_serial_t r;
    us_serial_reader(&r, rec, w.pos);
    US_TEST_CHECK(us_play_seen_read(p, &r, false) == US_OK && r.pos == w.pos && p->seen_movie == 0u);
    us_serial_reader(&r, rec, w.pos);
    US_TEST_CHECK(us_play_seen_read(p, &r, true) == US_OK && p->seen_movie == 0x8000000000000005ull);
    US_TEST_CHECK(!us_play_seen_reset(p));
    rec[3] ^= 0x40u; // another revision set
    us_serial_reader(&r, rec, w.pos);
    US_TEST_CHECK(us_play_seen_read(p, &r, true) == US_OK && p->seen_movie == 0u);
    US_TEST_CHECK(us_play_seen_reset(p) && !us_play_seen_reset(p)); // once
    us_serial_reader(&r, rec, w.pos - 1u);
    US_TEST_CHECK(us_play_seen_read(p, &r, false) == US_E_SAVE_CORRUPT);
}

// LR-52: a gflag or a gwork the session changes tells save the system record is dirty (its autosave schedule; a low
// battery makes a dirty one due); a store of the value it holds, and a session flag, do not.
static void check_system_dirty(void) {
    const uint32_t kind = 28u; // a val word: its kind in the top four bits, its index or value below
    const uint32_t lflag0 = (uint32_t)US_VAL_KIND_LFLAG << kind;
    const uint32_t gflag0 = (uint32_t)US_VAL_KIND_GFLAG << kind;
    const uint32_t gwork1 = (uint32_t)US_VAL_KIND_GWORK << kind | 1u;
    const struct {
        uint32_t dst;
        uint32_t src;
        bool dirty;
    } cases[] = {{lflag0, 1u, false}, {gflag0, 0u, false}, {gflag0, 1u, true}, {gwork1, 0u, false}, {gwork1, 9u, true}};
    for (uint32_t c = 0; c < sizeof cases / sizeof cases[0]; c++) {
        s_words = 0;
        emit(US_OP_SET, (const uint32_t[]){cases[c].dst, cases[c].src}, 2);
        emit(US_OP_END, NULL, 0);
        US_TEST_CHECK(package() && boot_save());
        US_TEST_CHECK(!us_save_system_due(true));
        run(true, (us_play_input_t){.blocked = false}, 20);
        US_TEST_CHECK(us_play_ended(&s_pt_play) && us_save_system_due(true) == cases[c].dirty);
    }
}

// render.md section 9: the scene holds the running unit's cross-fade pair table, from the session's first block on and
// again after a session's start re-initialises the scene (us_scene_unit at every block change; ruling LR-39).
static void check_scene_unit(void) {
    const uint32_t a = US_PACK_ID(US_ASSET_CLASS_BG, 1u);
    const uint32_t b = US_PACK_ID(US_ASSET_CLASS_BG, 2u);
    s_words = 0;
    OP(US_OP_WAIT, 50, 0);
    emit(US_OP_END, NULL, 0);
    s_pt_pairs[0][0] = a;
    s_pt_pairs[0][1] = b;
    s_pt_pair_count = 1;
    US_TEST_CHECK(package());
    s_pt_pair_count = 0;
    us_unit_pair_t pair;
    for (uint32_t k = 0; k < 2u; k++) { // two sessions: each start re-initialises the scene
        run(true, (us_play_input_t){0}, 2);
        US_TEST_CHECK(us_scene_pair(&s_pt_play.scene, a, b, &pair) && pair.from == a && pair.to == b);
        US_TEST_CHECK(!us_scene_pair(&s_pt_play.scene, b, a, &pair));
    }
}

// LR-34: play's own residency stalls count in diag's US_DIAG_STALLS, one per run of stalled steps: a sound's or a
// movie's header (here a MOVIE timed by its header, with the loader reading every third frame); the session's first
// block is a start's read, not a stall, and so is its first background (its load phase: check_load_phase).
static void check_stall_count(void) {
    static uint8_t head[64];
    static uint8_t pic[US_TEST_SECTOR + US_TEST_BLOCK];
    us_test_fill(head, 0, sizeof head);
    us_test_put32(head + 12, 25);      // [asset.movie] frames
    us_test_put16(head + 16, 25);      // fps_num
    us_test_put16(head + 18, 1);       // fps_den
    us_test_put32(head + 20, 1000000); // duration_us: its play length (ruling LR-87)
    const us_test_asset_t movies[1] = {{head, sizeof head, 0}};
    const us_test_asset_t bgs[1] = {
        {pic, us_test_picture(pic, sizeof pic, 0, 1, 1, 1, 1), us_test_picture_meta(pic, 0)}};
    us_test_package_t extra = {0};
    extra.assets[US_ASSET_CLASS_MOVIE] = movies;
    extra.count[US_ASSET_CLASS_MOVIE] = 1;
    extra.assets[US_ASSET_CLASS_BG] = bgs;
    extra.count[US_ASSET_CLASS_BG] = 1;
    s_words = 0;
    OP(US_OP_BG_SET, US_PACK_ID(US_ASSET_CLASS_BG, 0u)); // the session shows something: its load phase ends
    OP(US_OP_COMMIT_NOW, 0, 0);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_MOVIE, US_PACK_ID(US_ASSET_CLASS_MOVIE, 0u), US_MOVIE_SKIP_NEVER, 0, 0);
    emit(US_OP_END, NULL, 0);
    const us_play_hooks_t hooks = {.trace = record};
    US_TEST_CHECK(pt_package(s_code, s_words, &extra, &hooks));
    s_pt_pump_every = 3;
    const uint32_t stalls = us_diag_counter(US_DIAG_STALLS);
    run(true, (us_play_input_t){0}, 400);
    US_TEST_CHECK(us_play_ended(&s_pt_play) && s_ops == 5u && s_ends[3] >= s_ends[2] + 1000000u);
    US_TEST_CHECK(us_diag_counter(US_DIAG_STALLS) == stalls + 1u); // the header's run of stalled steps, once
    s_pt_pump_every = 1;
}

// The session's load phase (resources.md section 6, ruling W4-R16 S4): its first background, read before anything of
// the session is presented, is a start's read and counts no stall; a background no PRELOAD read, after the session's
// first present, counts one.
static void check_load_phase(void) {
    static uint8_t pics[2][US_TEST_SECTOR + US_TEST_BLOCK];
    us_test_asset_t bgs[2];
    for (uint32_t k = 0; k < 2u; k++) {
        bgs[k] =
            (us_test_asset_t){.bytes = pics[k], .size = us_test_picture(pics[k], sizeof pics[k], 0, 1, 1, 1, k + 1u)};
        bgs[k].meta = us_test_picture_meta(pics[k], 0);
    }
    us_test_package_t extra = {0};
    extra.assets[US_ASSET_CLASS_BG] = bgs;
    extra.count[US_ASSET_CLASS_BG] = 2;
    s_words = 0;
    OP(US_OP_BG_SET, US_PACK_ID(US_ASSET_CLASS_BG, 0u)); // the session's first frames: its start's read
    OP(US_OP_COMMIT_NOW, 0, 0);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_BG_SET, US_PACK_ID(US_ASSET_CLASS_BG, 1u)); // after its first present: a residency stall
    OP(US_OP_COMMIT_NOW, 0, 0);
    emit(US_OP_END, NULL, 0);
    const us_play_hooks_t hooks = {.trace = record};
    US_TEST_CHECK(pt_package(s_code, s_words, &extra, &hooks));
    const uint32_t stalls = us_diag_counter(US_DIAG_STALLS);
    run(true, (us_play_input_t){0}, 100);
    US_TEST_CHECK(us_play_ended(&s_pt_play) && s_ops == 6u);
    US_TEST_CHECK(us_diag_counter(US_DIAG_STALLS) == stalls + 1u); // the second background's, once
}

// Ruling LR-83: an op's picture facts come from whichever level of the picture's variant chain the cache holds (every
// level carries them alike): a background whose half was preloaded, the level its frames draw, runs its BG_SET at
// once, its first level (four blocks) never read.
static void check_facts_level(void) {
    static uint8_t pics[2][US_TEST_SECTOR + 4u * US_TEST_BLOCK];
    us_test_asset_t bgs[2];
    bgs[0] = (us_test_asset_t){.bytes = pics[0], .size = us_test_picture(pics[0], sizeof pics[0], 0, 2, 2, 1, 1)};
    bgs[0].meta = us_test_picture_meta(pics[0], 1); // its half follows it
    bgs[1] = (us_test_asset_t){.bytes = pics[1], .size = us_test_picture(pics[1], sizeof pics[1], 0, 1, 1, 1, 2)};
    us_test_put32(pics[1] + 4, 0x8000u); // stored_scale: the half
    us_test_put16(pics[1] + 36, 672u);   // src_w, src_h: the first level's frame
    us_test_put16(pics[1] + 38, 672u);
    bgs[1].meta = us_test_picture_meta(pics[1], 0);
    us_test_package_t extra = {0};
    extra.assets[US_ASSET_CLASS_BG] = bgs;
    extra.count[US_ASSET_CLASS_BG] = 2;
    s_words = 0;
    OP(US_OP_PRELOAD, US_PACK_ID(US_ASSET_CLASS_BG, 1u), 100, US_PRELOAD_FLAGS_PIN_UNTIL_USED);
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_BG_SET, US_PACK_ID(US_ASSET_CLASS_BG, 0u));
    OP(US_OP_COMMIT_NOW, 0, 0);
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    const us_play_hooks_t hooks = {.trace = record};
    US_TEST_CHECK(pt_package(s_code, s_words, &extra, &hooks));
    run(true, (us_play_input_t){0}, 100);
    const us_cache_stats_t st = us_cache_stats();
    US_TEST_CHECK(us_play_ended(&s_pt_play) && st.pictures == 1u && st.loading == 0u);
    US_TEST_CHECK(st.blocks - st.blocks_free == 1u && s_ops >= 3u && s_ends[2] == s_ends[1]);
}

// A layer's shake (the message window's, ruling W3-R45: its ticks on the motion manager's grid) is a TICKS requester as
// an object's is: its next request comes from that layer's own record of the ticks table (the objects', then the
// layers', play_fx.c's index), not from the table indexed by the layer's target value, past its end (the real
// package's window shakes met that read: T-HOSTRUN on the real data, the slice).
static void check_layer_shake_ticks(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    const us_play_hooks_t hooks = {.trace = record};
    US_TEST_CHECK(pt_package(s_code, s_words, NULL, &hooks));
    us_play_t *p = &s_pt_play;
    for (uint32_t i = 0; i < US_PLAY_TARGETS; i++) {
        p->led->shakes[i] = (us_play_ticks_t){0};
    }
    p->led->shakes[US_LIMIT_OBJECTS + us_play_layer(US_TARGET_WINDOW)] = (us_play_ticks_t){.first = 1000, .step = 500};
    const us_play_rq_t r = {.kind = US_PLAY_RQ_TICKS};
    const uint32_t key = us_play_key(US_TARGET_WINDOW, US_PLAY_LP_SHAKE);
    US_TEST_CHECK(us_play_rq_next_at(p, &r, key, 0, US_PLAY_ENDLESS) == 1000);
    US_TEST_CHECK(us_play_rq_next_at(p, &r, key, 1000, US_PLAY_ENDLESS) == 1500);
    US_TEST_CHECK(us_play_rq_next_at(p, &r, key, 1200, 1400) == US_PLAY_NONE);
}

static int us_play_unit_tests(void) {
    check_effect_gate();
    check_input();
    check_commit_frame();
    check_transition_finish();
    check_seen_section();
    check_system_dirty();
    check_scene_unit();
    check_stall_count();
    check_load_phase();
    check_facts_level();
    check_layer_shake_ticks();
    return us_test_result("test_play");
}

int main(int argc, char **argv) {
    if ((argc == 6 || argc == 7 || argc == 8 || argc == 10) && argv[1][0] == 'h') {
        return hostrun(argc, argv);
    }
    return us_play_unit_tests();
}
