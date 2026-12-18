// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// ui's state and its public calls (ui.md sections 1-3, system.md sections 1, 2 and 6; ADR-0053, ADR-0055, ADR-0068):
// which screen takes the pad, the open choice and MENU's screen over the reading, the backlog view, the player's
// hiding of the window, the panels (in-game menu, quick save menu, title), the config, the requests and the error
// screen, and the reading layout of ui.md section 1 applied to a frame's presses: Confirm advances (or picks the open
// choice's selected option), Cancel and START open the in-game menu (Cancel answers back on MENU's screen), SELECT
// the quick save menu, the triangle hides and shows the window, the square opens the backlog, R held skips, L
// switches auto mode. A press that changes what is shown does nothing else; while a screen is open or the window
// hidden nothing reaches the session (INV-SCR-8's menu and backlog), and `app` holds the reading
// (us_ui_pauses_session). The reading shows a mark of the mode that runs, skip or auto, in its corner (the player's
// modes, which `app` gives each frame). What ui asks of `app` (a load's resume, a new game, the title, a quit) are
// request bits. The system record's save at a safe point opens no screen: the session plays on while it writes
// (system.md section 1), and a request the player makes meanwhile waits for it under the busy screen.

#include "base/us_assert.h"
#include "ui/ui_int.h"

typedef struct state_t {
    const us_text_t *text;
    const us_text_block_t *texts;
    bool cross;
    bool hidden;          // the player hid the window
    uint8_t auto_to;      // the in-game menu's auto: the state the next reading sets (AUTO_NONE: none)
    bool skip_on;         // the in-game menu's skip: skip mode until a press or a choice stops it
    bool skip_held;       // skip mode the open choice suspended: it goes on after the answer unless the config says
                          // a choice stops it (ruling LR-286 (c))
    us_text_glyph_t *run; // the records of the run being drawn (ui's arena, US_UI_RECORDS)
    us_ui_keys_t keys;
    us_ui_frame_t frame; // the last frame's facts
    us_ui_screen_t screen;
    us_ui_screen_t back; // where the backlog, the config and the retry screen return
    us_ui_panel_t panel; // the panel of the screens MENU, QUICK and TITLE
    us_ui_list_t panel_list;
    us_ui_choice_t choice;
    us_ui_script_t script;
    us_ui_backlog_t backlog;
    uint32_t requests;
    us_err_t failed;
    us_ui_prims_t prims;
    bool art; // this frame's panel or config is drawn from the menus' art (us_ui_menuart_frame)
    // a request the player made while the system record's save at a safe point wrote, or the save screen's snapshot was
    // read: it starts once that one has ended (one request at a time), its screen busy meanwhile
    bool waiting;
    us_save_op_t waiting_op;
    uint32_t waiting_slot; // a manual slot's request: its slot
    us_ui_screen_t waiting_from;
    us_ui_screen_t save_back; // where the save screen returns
    bool replaying;           // the session is the gallery's scene replay: its end comes back to the replay's pages
} state_t;

static state_t s;

// The in-game menu's auto: none asked, auto mode off, on.
enum { AUTO_NONE = 0, AUTO_OFF = 1, AUTO_ON = 2 };

// Takes a buffer of US_UI_RECORDS glyph records from `arena` into *out.
static us_err_t records(us_mem_arena_t *arena, us_text_glyph_t **out) {
    void *p = NULL;
    const us_err_t err = us_mem_arena_take(arena, US_UI_RECORDS * (uint32_t)sizeof(us_text_glyph_t),
                                           (uint32_t)_Alignof(us_text_glyph_t), &p);
    *out = p;
    return err;
}

// Whether every interface text's records lie in the block's and name glyphs of the font (checked once: the draw
// gathers them as they are).
static bool texts_valid(void) {
    for (uint32_t i = 0; s.texts != NULL && i < s.texts->page_count; i++) {
        us_text_page_t p;
        us_text_page_read(s.texts->pages + (size_t)i * sizeof(us_text_page_t), &p);
        if (p.glyphs > US_UI_RECORDS || us_text_records(s.text, s.texts, p.first_glyph, p.glyphs, s.run) != US_OK) {
            return false;
        }
    }
    return true;
}

us_err_t us_ui_init(const us_ui_setup_t *setup, us_mem_arena_t *arena) {
    s = (state_t){.text = setup->text, .texts = setup->texts, .cross = setup->cross_confirms};
    s.choice.answer = US_UI_NO_ANSWER;
    s.script.answer = US_UI_NO_ANSWER;
    us_err_t err = us_ui_sys_init(setup->game_title, setup->strings, setup->strings_bytes);
    err = err == US_OK ? records(arena, &s.run) : err;
    err = err == US_OK ? records(arena, &s.choice.rec) : err;
    err = err == US_OK && !texts_valid() ? US_E_PACK_ASSET : err;
    err = err == US_OK ? us_ui_menuart_set(setup->layout, setup->layout_bytes) : err;
    err = err == US_OK ? us_ui_gallery_set(setup->gallery, setup->gallery_bytes) : err;
    err = err == US_OK ? us_ui_config_init(setup, arena) : err;
    return err == US_OK ? us_ui_save_init(arena, (uint32_t)US_UI_TEXT_CHARACTERS + setup->character_count) : err;
}

void us_ui_request(uint32_t bits) {
    s.requests |= bits;
}

uint32_t us_ui_requests(void) {
    const uint32_t r = s.requests;
    s.requests = 0;
    return r;
}

const us_text_block_t *us_ui_texts(void) {
    return s.texts;
}

const us_text_t *us_ui_session_text(void) {
    return s.text;
}

bool us_ui_cross(void) {
    return s.cross;
}

// A package error ui found: the first is kept.
static void fail(us_err_t err) {
    if (err != US_OK && s.failed == US_OK) {
        s.failed = err;
    }
}

// The session's overlays, view and modes put away (a load, a new session, the title).
static void close_session(void) {
    s.choice.count = 0;
    s.choice.answer = US_UI_NO_ANSWER;
    s.script.count = 0;
    s.script.answer = US_UI_NO_ANSWER;
    s.hidden = false;
    s.auto_to = AUTO_NONE;
    s.skip_on = false;
    s.skip_held = false;
}

// Shows screen `to` where a request or a load ends: under the error screen when it shows (the screen its retry
// returns to), else at once.
static void land(us_ui_screen_t to) {
    if (s.screen == US_UI_SCREEN_ERROR) {
        s.back = to;
    } else {
        s.screen = to;
    }
}

// A game record has been applied: the session resumes from it.
static void loaded(void) {
    close_session();
    land(US_UI_SCREEN_NONE);
    us_ui_request(US_UI_REQ_LOADED);
}

// ---- the panels ----------------------------------------------------------------------------------------------------

// Which panel buttons may be taken now: the title loads whatever the script allows (no session to keep).
static us_ui_able_t able_now(void) {
    const bool title = s.panel == US_UI_PANEL_TITLE || s.panel == US_UI_PANEL_EXTRA;
    const bool replay = !title && s.replaying; // a scene replay saves and loads nothing (e3dd504bb9e48c4b:506-514)
    return (us_ui_able_t){.save = !title && !replay && s.frame.save_ok,
                          .load = title || (!replay && s.frame.load_ok),
                          .extra = title && s.frame.extra,
                          .gallery = title && us_ui_gallery_offered(&s.frame),
                          .music = title && us_ui_gallery_music(&s.frame),
                          .pictures = title && us_ui_gallery_pictures(&s.frame),
                          .replay = replay,
                          .art = s.art,
                          .backlog = !title && us_text_backlog_count(s.text) > 0u,
                          .auto_on = s.frame.auto_mode};
}

static void panel_open(us_ui_screen_t screen, us_ui_panel_t p) {
    bool ok[US_UI_ITEMS];
    s.panel = p;
    const us_ui_able_t a = able_now();
    us_ui_panel_able(p, &a, ok);
    us_ui_list_start(&s.panel_list, us_ui_panel_items(p, &a), ok);
    s.screen = screen;
}

// Starts request `op` (of manual slot `slot`) from screen `from`.
static void start_request(us_save_op_t op, uint32_t slot, us_ui_screen_t from) {
    if (op == US_SAVE_MANUAL_SAVE || op == US_SAVE_MANUAL_LOAD) {
        us_ui_sys_start_slot(op, slot, from, &s.frame);
    } else {
        us_ui_sys_start(op, from, &s.frame);
    }
}

// Starts save request `op` (of manual slot `slot`) from the screen open now; while the system record's save at a safe
// point writes or the save screen's snapshot is read, it waits for it (us_ui_dialogs starts it).
static void request_slot(us_save_op_t op, uint32_t slot) {
    if (us_ui_sys_running() || us_ui_save_reading()) {
        // a request of ui's own runs under a busy screen: only those two run while a screen takes the pad
        US_ASSERT((us_ui_save_reading() || us_ui_sys_background()) && !s.waiting);
        s.waiting = true;
        s.waiting_op = op;
        s.waiting_slot = slot;
        s.waiting_from = s.screen;
    } else {
        start_request(op, slot, s.screen);
    }
    s.screen = US_UI_SCREEN_BUSY;
}

// Starts save request `op` from the screen open now (request_slot).
static void request(us_save_op_t op) {
    request_slot(op, 0);
}

// The request that waited starts.
static void start_waiting(void) {
    if (s.waiting) {
        s.waiting = false;
        start_request(s.waiting_op, s.waiting_slot, s.waiting_from);
    }
}

// Opens the save screen loading or saving (saving only in a session whose save may be taken now) over the screen open
// now; a slot index not known yet (an older build's system record, or none) is learnt first, once (the scan).
static void save_open(bool loading) {
    us_ui_save_open(loading, s.screen != US_UI_SCREEN_TITLE && s.frame.save_ok);
    s.save_back = s.screen;
    s.screen = US_UI_SCREEN_SAVE;
    if (!us_save_slots_known()) {
        request(US_SAVE_SLOT_SCAN);
    }
}

// The screen the busy screen's request started from (the one that waits, else the one that runs).
static us_ui_screen_t busy_from(void) {
    return s.waiting ? s.waiting_from : us_ui_sys_from();
}

// Asks the player before button `a` leaves the reading or the game (ruling LR-286 (a)): the Yes/No question over the
// screen open now, No selected.
static void ask(us_ui_act_t a) {
    us_ui_ask_open(a, s.screen);
    s.screen = US_UI_SCREEN_CONFIRM;
}

// The save screen's input: back, a save (asked first over a slot that holds one), a load.
static void save_input(const us_ui_keys_t *k) {
    switch (us_ui_save_input(k)) {
    case US_UI_SAVE_BACK:
        s.screen = s.save_back;
        break;
    case US_UI_SAVE_WRITE:
        request_slot(US_SAVE_MANUAL_SAVE, us_ui_save_slot());
        break;
    case US_UI_SAVE_ASK:
        ask(US_UI_ACT_OVERWRITE);
        break;
    case US_UI_SAVE_LOAD:
        request_slot(US_SAVE_MANUAL_LOAD, us_ui_save_slot());
        break;
    case US_UI_SAVE_NONE:
    default:
        break;
    }
}

// Opens title panel `p` (its first column or its second) with the button that does `which` selected (the first when
// it is not there).
static void panel_on(us_ui_panel_t p, us_ui_act_t which) {
    panel_open(US_UI_SCREEN_TITLE, p);
    const us_ui_able_t a = able_now();
    for (uint32_t i = 0; i < us_ui_panel_items(p, &a); i++) {
        s.panel_list.selected = us_ui_panel_act(p, &a, i) == which ? i : s.panel_list.selected;
    }
}

// The title's second column (Extra opens it in the first's place, Back closes it: 01b1723b5f91e89c:149, :155) and the
// gallery's screens its buttons open.
static void gallery_act(us_ui_act_t a) {
    if (a == US_UI_ACT_GALLERY) {
        panel_open(US_UI_SCREEN_TITLE, US_UI_PANEL_EXTRA);
    } else if (a == US_UI_ACT_BACK) {
        panel_on(US_UI_PANEL_TITLE, US_UI_ACT_GALLERY);
    } else if (a == US_UI_ACT_MUSIC) {
        us_ui_music_open();
        s.screen = US_UI_SCREEN_MUSIC;
    } else {
        us_ui_gallery_open(a == US_UI_ACT_REPLAY, false);
        s.screen = US_UI_SCREEN_GALLERY;
    }
}

// Does what a panel's button does; `asked` once the player has said Yes to a button that leaves.
static void act(us_ui_act_t a, bool asked) {
    if ((a == US_UI_ACT_TITLE || a == US_UI_ACT_EXIT) && !asked) {
        ask(a);
        return;
    }
    switch (a) {
    case US_UI_ACT_SAVE:
        save_open(false);
        break;
    case US_UI_ACT_LOAD:
        save_open(true);
        break;
    case US_UI_ACT_OVERWRITE: // the player said Yes over the save screen
        request_slot(US_SAVE_MANUAL_SAVE, us_ui_save_slot());
        break;
    case US_UI_ACT_QUICK_SAVE:
        request(US_SAVE_QUICK_SAVE);
        break;
    case US_UI_ACT_QUICK_LOAD:
        request(US_SAVE_QUICK_LOAD);
        break;
    case US_UI_ACT_CONTINUE: // the newest game record: the one the system record names, else every save's (save's)
        request(US_SAVE_CONTINUE);
        break;
    case US_UI_ACT_LAST_CHOICE: // a load like the others: checked, prepared over frames, applied
        request(US_SAVE_CHOICE_LOAD);
        break;
    case US_UI_ACT_BACKLOG:
        us_ui_backlog_open(&s.backlog);
        s.back = s.screen;
        s.screen = US_UI_SCREEN_BACKLOG;
        break;
    case US_UI_ACT_AUTO: // the state the button shows, switched
        s.auto_to = s.frame.auto_mode ? AUTO_OFF : AUTO_ON;
        s.screen = US_UI_SCREEN_NONE;
        break;
    case US_UI_ACT_SKIP:
        s.skip_on = true;
        s.screen = US_UI_SCREEN_NONE;
        break;
    case US_UI_ACT_CONFIG:
        us_ui_config_open();
        s.back = s.screen;
        s.screen = US_UI_SCREEN_CONFIG;
        break;
    case US_UI_ACT_TITLE:    // the session ends: the system record first ("on return to title"), then the title
        s.replaying = false; // a replay's title leaves the gallery too (8ba14d69f5ae208f:114-117, sub_05af)
        close_session();
        us_ui_request(US_UI_REQ_TITLE);
        panel_open(US_UI_SCREEN_TITLE, US_UI_PANEL_TITLE);
        request(US_SAVE_SYSTEM_SAVE);
        break;
    case US_UI_ACT_NEW_GAME:
    case US_UI_ACT_EXTRA:
        close_session();
        us_save_last_choice_clear();
        s.screen = US_UI_SCREEN_NONE;
        us_ui_request(a == US_UI_ACT_NEW_GAME ? US_UI_REQ_NEW_GAME : US_UI_REQ_EXTRA);
        break;
    case US_UI_ACT_HIDE: // as the triangle: the window hidden until a press shows it
        s.screen = US_UI_SCREEN_NONE;
        s.hidden = true;
        break;
    case US_UI_ACT_EXIT: // the game ends as HOME's quit ends it (app)
        s.screen = US_UI_SCREEN_NONE;
        us_ui_request(US_UI_REQ_EXIT);
        break;
    case US_UI_ACT_GALLERY:
    case US_UI_ACT_BACK:
    case US_UI_ACT_CG:
    case US_UI_ACT_REPLAY:
    case US_UI_ACT_MUSIC:
        gallery_act(a);
        break;
    case US_UI_ACT_NONE:
    default:
        break;
    }
}

// A panel's input: Cancel closes the menus (START the in-game menu, SELECT the quick save menu, as they opened);
// Confirm on a button that may be taken does what it does.
static void panel_input(const us_ui_keys_t *k) {
    bool ok[US_UI_ITEMS];
    const us_ui_able_t a = able_now();
    us_ui_panel_able(s.panel, &a, ok);
    if (s.panel == US_UI_PANEL_EXTRA && (k->pressed & US_PAD_CANCEL) != 0u) { // as its Back
        panel_on(US_UI_PANEL_TITLE, US_UI_ACT_GALLERY);
        return;
    }
    const uint32_t closes = s.panel == US_UI_PANEL_TITLE || s.panel == US_UI_PANEL_EXTRA ? 0u
                            : s.panel == US_UI_PANEL_MENU ? US_PAD_CANCEL | US_PAD_START
                                                          : US_PAD_CANCEL | US_PAD_SELECT;
    if ((k->pressed & closes) != 0u) {
        s.screen = US_UI_SCREEN_NONE;
        return;
    }
    us_ui_list_input(&s.panel_list, k, ok);
    if ((k->pressed & US_PAD_CONFIRM) != 0u && ok[s.panel_list.selected]) {
        act(us_ui_panel_act(s.panel, &a, s.panel_list.selected), false);
    }
}

// The question's input (ui_panel.c): answered, back to the screen it was asked on; Yes does what its button does.
static void ask_input(const us_ui_keys_t *k) {
    const int32_t answer = us_ui_ask_input(k);
    if (answer >= 0) {
        s.screen = us_ui_ask_from();
    }
    if (answer == (int32_t)US_UI_ASK_YES) {
        act(us_ui_ask_act(), true);
    }
}

// The gallery's screens' input (ui_gallery.c moves between its own screens): back to the title's second column, or a
// scene replay's session (a new game's, from the replay's unit; its end comes back to the replay's pages).
static void gallery_input(const us_ui_keys_t *k) {
    us_ui_act_t back = US_UI_ACT_NONE;
    const us_ui_gallery_act_t a = us_ui_gallery_step(&s.screen, k, &s.frame, &back);
    if (a == US_UI_GALLERY_BACK) {
        panel_on(US_UI_PANEL_EXTRA, back);
    } else if (a == US_UI_GALLERY_REPLAY) {
        close_session();
        us_save_last_choice_clear();
        s.replaying = true;
        s.screen = US_UI_SCREEN_NONE;
        us_ui_request(US_UI_REQ_REPLAY);
    }
}

// ---- the reading ---------------------------------------------------------------------------------------------------

// The reading layout of a frame with no screen open: what the session gets, and what opens or hides.
static us_ui_reading_t reading(const us_ui_keys_t *k) {
    us_ui_reading_t r = {.blocked = true};
    const uint32_t pressed = k->pressed;
    if (!s.frame.session) {
        return r;
    }
    if (s.hidden) { // any of the buttons a player presses to go on shows the window again, and does only that
        s.hidden = (pressed & (US_PAD_CONFIRM | US_PAD_CANCEL | US_PAD_TRIANGLE)) == 0u;
        return r;
    }
    const bool script = s.script.count > 0u;
    if ((pressed & US_PAD_TRIANGLE) != 0u) {
        s.hidden = true;
    } else if ((pressed & US_PAD_SQUARE) != 0u && us_text_backlog_count(s.text) > 0u) {
        us_ui_backlog_open(&s.backlog);
        s.back = US_UI_SCREEN_NONE;
        s.screen = US_UI_SCREEN_BACKLOG;
    } else if ((pressed & US_PAD_START) != 0u || ((pressed & US_PAD_CANCEL) != 0u && !script)) {
        us_ui_sys_icon(); // the scene as it was when the menu opened
        panel_open(US_UI_SCREEN_MENU, US_UI_PANEL_MENU);
    } else if ((pressed & US_PAD_SELECT) != 0u) {
        us_ui_sys_icon();
        panel_open(US_UI_SCREEN_QUICK, US_UI_PANEL_QUICK);
    } else {
        const bool choice = s.choice.count > 0u && !s.choice.closing;
        if (choice) {
            us_ui_choice_input(&s.choice, k); // the open choice takes the D-pad and Confirm
        }
        if (script) {
            us_ui_script_input(&s.script, k); // MENU's screen takes them and Cancel
        }
        const bool overlay = choice || script;
        s.skip_on = s.skip_on && !overlay && (pressed & (US_PAD_CONFIRM | US_PAD_CANCEL | US_PAD_R)) == 0u;
        r.blocked = false;
        r.confirm = !overlay && (pressed & US_PAD_CONFIRM) != 0u;
        r.skip = (k->held & US_PAD_R) != 0u || s.skip_on;
        const bool asked = s.auto_to != AUTO_NONE && (s.auto_to == AUTO_ON) != s.frame.auto_mode;
        r.auto_toggle = (pressed & US_PAD_L) != 0u || asked;
        s.auto_to = AUTO_NONE;
    }
    return r;
}

us_ui_reading_t us_ui_input(const us_pad_t *pad) {
    us_ui_keys_update(&s.keys, pad);
    const us_ui_keys_t *k = &s.keys;
    switch (s.screen) {
    case US_UI_SCREEN_NONE:
        return reading(k);
    case US_UI_SCREEN_BACKLOG:
        if (us_ui_backlog_input(&s.backlog, s.text, k)) {
            s.screen = s.back;
        }
        break;
    case US_UI_SCREEN_MENU:
    case US_UI_SCREEN_QUICK:
    case US_UI_SCREEN_TITLE:
        panel_input(k);
        break;
    case US_UI_SCREEN_CONFIG:
        if (us_ui_config_input(k, s.art)) { // leaving the config saves the system record (system.md section 1)
            s.screen = s.back;
            request(US_SAVE_SYSTEM_SAVE);
        }
        break;
    case US_UI_SCREEN_ERROR: {
        const uint32_t req = us_ui_error_input(k);
        us_ui_request(req);
        if (req == US_UI_REQ_RETRY) {
            s.screen = s.back;
        }
        break;
    }
    case US_UI_SCREEN_CONFIRM:
        ask_input(k);
        break;
    case US_UI_SCREEN_SAVE:
        save_input(k);
        break;
    case US_UI_SCREEN_GALLERY:
    case US_UI_SCREEN_VIEWER:
    case US_UI_SCREEN_MUSIC:
        gallery_input(k);
        break;
    case US_UI_SCREEN_BUSY: // a request runs under the notice
    default:
        break;
    }
    return (us_ui_reading_t){.blocked = true};
}

// The screen of the menus' art screen `screen` is drawn as: the title's, the in-game menu's (the quick save menu's
// too), the config's, the question's the screen's it lies over; none for the others.
static us_ui_screen_t art_screen(us_ui_screen_t screen) {
    if (screen == US_UI_SCREEN_CONFIRM) {
        screen = us_ui_ask_from();
    }
    switch (screen) {
    case US_UI_SCREEN_TITLE:
    case US_UI_SCREEN_MENU:
    case US_UI_SCREEN_CONFIG:
    case US_UI_SCREEN_SAVE:
    case US_UI_SCREEN_GALLERY:
    case US_UI_SCREEN_MUSIC:
        return screen;
    case US_UI_SCREEN_VIEWER: // over the page it fades out of
        return US_UI_SCREEN_GALLERY;
    case US_UI_SCREEN_QUICK:
        return US_UI_SCREEN_MENU;
    case US_UI_SCREEN_NONE:
    case US_UI_SCREEN_BACKLOG:
    case US_UI_SCREEN_BUSY:
    case US_UI_SCREEN_ERROR:
    case US_UI_SCREEN_CONFIRM:
    default:
        return US_UI_SCREEN_NONE;
    }
}

void us_ui_frame(const us_ui_frame_t *f) {
    s.frame = *f;
    us_ui_config_speakers(f->speakers);
    (void)us_ui_choice_level(&s.choice, f->scene_us); // a fade out that has run closes the overlay
    const us_ui_screen_t art = art_screen(s.screen == US_UI_SCREEN_BUSY ? busy_from() : s.screen);
    s.art = art != US_UI_SCREEN_NONE && us_ui_menuart_frame(art);
    if (art == US_UI_SCREEN_NONE) {
        us_ui_menuart_close();
    }
    us_ui_menuart_hold(art != US_UI_SCREEN_NONE && !s.art); // its art still being read: the last frame held
    us_ui_gallery_frame(s.screen, us_ui_config()->effects); // the open page's thumbnails, the viewer's pictures
    us_ui_choice_art(&s.choice);                            // the open choice's pictures, needed while it is up
    if (s.screen == US_UI_SCREEN_SAVE) { // the snapshot of the slot under the cursor, read while nothing else runs
        us_ui_save_frame(!us_ui_sys_running() && !s.waiting);
    }
}

void us_ui_title(void) {
    close_session();
    if (s.replaying) { // a scene replay's end: back to the replay's pages (8ba14d69f5ae208f:114-117)
        s.replaying = false;
        if (!s.waiting && !us_ui_sys_running()) {
            us_ui_gallery_open(true, true);
            s.screen = US_UI_SCREEN_GALLERY;
            return;
        }
    }
    if (s.waiting || (us_ui_sys_running() && !us_ui_sys_background())) { // the title once the player's request ends
        s.panel = US_UI_PANEL_TITLE;
        bool ok[US_UI_ITEMS];
        const us_ui_able_t a = able_now();
        us_ui_panel_able(s.panel, &a, ok);
        us_ui_list_start(&s.panel_list, us_ui_panel_items(s.panel, &a), ok);
        if (s.waiting) {
            s.waiting_from = US_UI_SCREEN_TITLE;
        } else {
            us_ui_sys_return(US_UI_SCREEN_TITLE);
        }
        return;
    }
    panel_open(US_UI_SCREEN_TITLE, US_UI_PANEL_TITLE); // the system record's save at a safe point goes on under it
}

us_ui_screen_t us_ui_screen(void) {
    return s.screen;
}

// Whether `screen` covers the scene (a request's: the screen it started from).
static bool covers(us_ui_screen_t screen) {
    if (screen == US_UI_SCREEN_BUSY) {
        screen = busy_from();
    }
    return screen != US_UI_SCREEN_NONE;
}

bool us_ui_window_hidden(void) {
    return s.hidden || covers(s.screen);
}

bool us_ui_pauses_session(void) {
    return s.screen != US_UI_SCREEN_NONE || s.hidden;
}

// ---- play's hooks, the requests, the errors ------------------------------------------------------------------------

void us_ui_choice_open(void *ctx, const us_text_block_t *b, const uint32_t *pages, uint32_t count, uint64_t in_us,
                       uint32_t fade_us, uint32_t out_us) {
    (void)ctx;
    fail(us_ui_choice_start(&s.choice, s.text, b, pages, count, in_us, fade_us, out_us));
    // a choice suspends skip mode, and auto mode where the config says a choice stops it (b566d4fa0f3a2c1c:263-311)
    s.skip_held = s.skip_on;
    s.skip_on = false;
    if (s.frame.auto_mode && us_ui_config()->choice_stops_auto) {
        s.auto_to = AUTO_OFF;
    }
}

void us_ui_choice_pictures(void *ctx, const uint32_t *pictures, const uint32_t *places, uint32_t count) {
    (void)ctx;
    if (count == s.choice.count && count > 0u) {
        us_ui_choice_set_pictures(&s.choice, pictures, places, count);
    }
}

int32_t us_ui_choice_take(void *ctx) {
    (void)ctx;
    if (s.script.count > 0u) {
        return us_ui_script_poll(&s.script);
    }
    const int32_t answer = us_ui_choice_poll(&s.choice, s.frame.scene_us);
    if (answer != US_UI_NO_ANSWER) { // the answer taken: the skip mode the choice suspended goes on, or not
        s.skip_on = s.skip_held && !us_ui_config()->choice_stops_skip;
        s.skip_held = false;
    }
    return answer;
}

void us_ui_menu_open(void *ctx, const uint8_t *menu, uint32_t bytes, const bool *offered) {
    (void)ctx;
    fail(us_ui_script_start(&s.script, menu, bytes, offered));
    s.skip_on = false; // a menu stops skip
}

void us_ui_dialogs(void) {
    us_ui_notice_tick();
    if (us_ui_save_reading()) { // the save screen's snapshot (no request of ui_sys runs meanwhile)
        if (!us_ui_save_read_update()) {
            start_waiting();
        }
        return;
    }
    us_save_outcome_t out;
    us_save_op_t op = US_SAVE_SYSTEM_LOAD;
    us_ui_screen_t from = US_UI_SCREEN_NONE;
    const bool background = us_ui_sys_background();
    if (!us_ui_sys_update(&out, &op, &from)) {
        return;
    }
    if (background) { // the system record's save at a safe point: no screen to leave; a failure retries later
        if (out.err != US_OK) {
            us_ui_notice(us_ui_error_text(out.err));
        }
        start_waiting();
        return;
    }
    const bool game_load =
        op == US_SAVE_QUICK_LOAD || op == US_SAVE_MANUAL_LOAD || op == US_SAVE_CONTINUE || op == US_SAVE_CHOICE_LOAD;
    if (out.err == US_OK && game_load) {
        loaded();
        return;
    }
    // a quick save returns to the reading; the system record's save, a manual slot's (the save screen stays, as the
    // copy's), the slot scan, a cancel or a failure where it started
    const bool stays = op == US_SAVE_SYSTEM_SAVE || op == US_SAVE_MANUAL_SAVE || op == US_SAVE_SLOT_SCAN;
    land(out.err == US_OK && !stays ? US_UI_SCREEN_NONE : from);
    if (out.err != US_OK && out.err != US_E_SAVE_CANCELLED) {
        us_ui_notice(us_ui_error_text(out.err));
    }
}

bool us_ui_safe_point(bool battery_low) {
    if (s.screen != US_UI_SCREEN_NONE || us_ui_sys_running() || !us_save_system_due(battery_low)) {
        return false;
    }
    us_ui_sys_autosave(&s.frame);
    return true;
}

bool us_ui_request_running(void) {
    return us_ui_sys_running() || s.waiting || us_ui_save_reading();
}

bool us_ui_request_waiting(void) {
    return s.waiting;
}

void us_ui_drop_waiting(void) {
    if (s.waiting) {
        s.waiting = false;
        land(s.waiting_from);
    }
}

void us_ui_error_show(us_err_t err, const us_key_site_t *site) {
    if (us_err_severity(err) == US_ERR_SEVERITY_RECOVER) {
        us_ui_notice(us_ui_error_text(err));
        return;
    }
    us_ui_error_open(err, site);
    if (s.screen != US_UI_SCREEN_ERROR) {
        s.back = s.screen;
    }
    s.screen = US_UI_SCREEN_ERROR;
}

us_err_t us_ui_error(void) {
    return s.failed;
}

// ---- the draw ------------------------------------------------------------------------------------------------------

// Lays the open panel out into the frame's primitives.
static void lay_panel(void) {
    bool ok[US_UI_ITEMS];
    const us_ui_able_t a = able_now();
    us_ui_panel_able(s.panel, &a, ok);
    us_ui_panel_prims(s.panel, &s.panel_list, ok, &a, &s.prims);
}

// Lays screen `screen` out into the frame's primitives (not a request's).
static void lay(us_ui_screen_t screen) {
    switch (screen) {
    case US_UI_SCREEN_NONE:
        if (!s.hidden) {
            us_ui_choice_prims(&s.choice, us_ui_choice_level(&s.choice, s.frame.scene_us), &s.prims);
            us_ui_script_prims(&s.script, &s.prims);
            us_ui_mode_prims(&s.frame, &s.prims);
        }
        break;
    case US_UI_SCREEN_BACKLOG:
        us_ui_backlog_prims(&s.backlog, s.text, &s.prims);
        break;
    case US_UI_SCREEN_MENU:
    case US_UI_SCREEN_QUICK:
    case US_UI_SCREEN_TITLE:
        lay_panel();
        break;
    case US_UI_SCREEN_CONFIG:
        us_ui_config_prims(&s.prims, s.art);
        break;
    case US_UI_SCREEN_ERROR:
        us_ui_error_prims(&s.prims);
        break;
    case US_UI_SCREEN_CONFIRM: // over the screen it was asked on
        if (us_ui_ask_from() == US_UI_SCREEN_SAVE) {
            us_ui_save_prims(&s.prims, s.art);
        } else {
            lay_panel();
        }
        us_ui_ask_prims(s.art, &s.prims);
        break;
    case US_UI_SCREEN_SAVE:
        us_ui_save_prims(&s.prims, s.art);
        break;
    case US_UI_SCREEN_GALLERY:
    case US_UI_SCREEN_VIEWER:
    case US_UI_SCREEN_MUSIC:
        us_ui_gallery_lay(screen, &s.prims, s.art, &s.frame);
        break;
    case US_UI_SCREEN_BUSY: // laid out as the screen it started from
    default:
        break;
    }
}

const us_ui_prims_t *us_ui_frame_prims(void) {
    s.prims.n = 0;
    if (!us_ui_holds_frame()) {                                      // a held frame lays out nothing: it is not drawn
        lay(s.screen == US_UI_SCREEN_BUSY ? busy_from() : s.screen); // under the system's dialog or the notice
    }
    if (s.screen != US_UI_SCREEN_ERROR && !us_ui_holds_frame()) {
        us_ui_notice_prims(&s.prims);
    }
    return &s.prims;
}

void us_ui_draw(void) {
    us_ui_emit(us_ui_frame_prims(), s.text, s.run);
}

const us_ui_choice_t *us_ui_choice_state(void) {
    return &s.choice;
}

const us_ui_script_t *us_ui_script_state(void) {
    return &s.script;
}

const us_ui_backlog_t *us_ui_backlog_state(void) {
    return &s.backlog;
}
