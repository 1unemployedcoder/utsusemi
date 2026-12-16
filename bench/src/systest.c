// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Stage 0 system bench (EBOOT subahibi_sys): the PSP save dialog and sleep/resume.
//
// save: sceUtilitySavedata with a 32 KiB blob, title/detail text and an ICON0 that is a
//   screenshot of this screen scaled to 144x80 and encoded on the PSP as PNG (stored deflate),
//   the way the engine will make save thumbnails. AUTOSAVE -> AUTOLOAD runs unattended and the
//   files the firmware wrote (ICON0.PNG, PARAM.SFO TITLE) are checked on the card; SAVE -> LOAD
//   and LISTSAVE -> LISTLOAD (3 slots) need the owner to confirm in the dialogs. Every load is
//   compared byte for byte with what was saved for that slot. (check2 uses the auto pair and
//   one SAVE/LOAD dialog pair, see check2.c.)
// sleep: a reader thread streams a 16 MiB file with a known pattern from the Memory Stick
//   (verifying every word) while an audio thread plays an MP3 through sceAudiocodec. The owner
//   suspends with the power switch and resumes. A power callback reports the events; on
//   suspend the reader closes its file and the audio thread stops; on resume the reader
//   reopens and seeks back, the audio thread first tries its old decoder context (recorded),
//   then reinitialises it. Reads hold scePowerLock so a suspend never cuts a read in half.
#include "systest.h"

#include <malloc.h>
#include <stdio.h>
#include <string.h>

#include <pspctrl.h>
#include <pspdisplay.h>
#include <pspgu.h>
#include <pspiofilemgr.h>
#include <pspkernel.h>
#include <psppower.h>
#include <psprtc.h>
#include <psputility.h>

#include "avmath.h"
#include "avsys.h"
#include "bench.h"
#include "ge.h"
#include "media.h"
#include "mp3dec.h"

// ---------------------------------------------------------------------------------------
// save dialog
//
// Hardware run 2026-11-28 (PSP-3000, 6.61): every save returned 0x80110388
// (SCE_UTILITY_SAVEDATA_ERROR_SAVE_PARAM), the dialog loads 0x80110308 (LOAD_PARAM) and the
// auto load 0x80110307 (LOAD_NO_DATA: nothing had been saved); PPSSPP accepted the same
// parameters. Cause: secureVersion 0 ("let the firmware choose") with an all-zero key. The
// pspautotests savedata test that ran on a PSP records exactly these codes for that
// combination under every SDK version from 1.50 to 6.60 (tests/utility/savedata/
// secureversion.expected: "Save version 0 (no key): Save error with secureVersion=0:
// 80110388", "Version 1/0 (no key): Load error: 80110308"), and "Version 0/0: Data matched"
// once a key is set. PPSSPP checks the key only for secureVersion 2 and 3
// (provenance.md PF-2). So the saves now carry a fixed 16-byte
// game key with secureVersion 0, for saving and loading alike (the firmware then encrypts
// DATA.BIN; ICON0.PNG and PARAM.SFO stay plain).
// Also changed, as hedges without evidence of a firmware check: the game name now has the
// product-code shape of the hardware-tested saves (4 letters + 5 digits, "TEST99901" there)
// and save names are upper case ("ABC", "F1" there).
// ICON0 was already the standard 144x80 (a stored-deflate PNG: 144*80*3 + 80 filter bytes +
// PNG/zlib framing = 34,708 bytes); it is kept, and now checked byte for byte on the card.

#define SAVE_GAME      "SUBA00001"
#define SAVE_ROOT      "ms0:/PSP/SAVEDATA/"
#define BLOB_BYTES     (32 * 1024)
#define ICON_W         144
#define ICON_H         80
#define SAVE_TITLE     "Subahibi Stage 0"
#define DIALOG_TIMEOUT 0x7FFF0001 // run_dialog: the dialog did not close in time (not a firmware code)

static const char SAVE_KEY[16] = {0x53, 0x75, 0x62, 0x61, 0x68, 0x69, 0x62, 0x69,
                                  0x2D, 0x50, 0x53, 0x50, 0x33, 0x4B, 0x21, 0x07};

static SceUtilitySavedataParam g_sp;
static uint8_t g_blob[BLOB_BYTES] __attribute__((aligned(64)));
static uint8_t g_back[BLOB_BYTES] __attribute__((aligned(64)));
static uint8_t *g_icon;
static size_t g_icon_size;
static char g_slots[4][20] = {"SLOT1", "SLOT2", "SLOT3", ""};
static int g_dialog_stuck; // a dialog did not close: the utility is still busy

static void blob_fill(uint8_t *b, const char *save_name) {
    uint32_t s = crc32_buf(save_name, strlen(save_name)) | 1u;
    memcpy(b, "SUBAHIBI-SAVE-01", 16);
    for (int i = 16; i < BLOB_BYTES; i += 4) {
        const uint32_t v = xs32(&s);
        memcpy(b + i, &v, 4);
    }
}

// ICON0 = this screen (the status log on framebuffer 1) scaled to 144x80, with a border.
static void make_icon(void) {
    uint8_t *rgb = (uint8_t *)malloc(ICON_W * ICON_H * 3);
    const size_t cap = png_stored_bound(ICON_W, ICON_H);
    if (!g_icon) {
        g_icon = (uint8_t *)memalign(64, cap);
    }
    if (!rgb || !g_icon) {
        free(rgb);
        return;
    }
    const uint32_t *fb = (const uint32_t *)VRAM_UNCACHED(OFF_FB1);
    for (int y = 0; y < ICON_H; y++) {
        for (int x = 0; x < ICON_W; x++) {
            uint32_t p = fb[(y * SCR_H / ICON_H) * FB_STRIDE + x * SCR_W / ICON_W];
            if (x < 3 || y < 3 || x >= ICON_W - 3 || y >= ICON_H - 3) {
                p = 0xFF40A0FFu; // orange frame (8888 is ABGR)
            } else if ((p & 0xFFFFFF) == 0) {
                p = 0xFF402010u; // dark blue background instead of black
            }
            uint8_t *o = rgb + (y * ICON_W + x) * 3;
            o[0] = (uint8_t)p;
            o[1] = (uint8_t)(p >> 8);
            o[2] = (uint8_t)(p >> 16);
        }
    }
    g_icon_size = png_stored_rgb(g_icon, cap, rgb, ICON_W, ICON_H);
    free(rgb);
}

static void sp_init(int mode, const char *save_name, uint8_t *buf, int list) {
    memset(&g_sp, 0, sizeof(g_sp));
    g_sp.base.size = sizeof(g_sp); // 1536, the newest of the three layouts the firmware takes
    sceUtilityGetSystemParamInt(PSP_SYSTEMPARAM_ID_INT_LANGUAGE, &g_sp.base.language);
    sceUtilityGetSystemParamInt(PSP_SYSTEMPARAM_ID_INT_BUTTON_SWAP, &g_sp.base.buttonSwap);
    g_sp.base.graphicsThread = 0x11;
    g_sp.base.accessThread = 0x13;
    g_sp.base.fontThread = 0x12;
    g_sp.base.soundThread = 0x10;
    g_sp.mode = (PspUtilitySavedataMode)mode;
    g_sp.overwrite = 1;
    strcpy(g_sp.gameName, SAVE_GAME);
    strcpy(g_sp.saveName, save_name);
    if (list) {
        g_sp.saveNameList = g_slots;
    }
    strcpy(g_sp.fileName, "DATA.BIN");
    g_sp.dataBuf = buf;
    g_sp.dataBufSize = BLOB_BYTES;
    g_sp.dataSize = BLOB_BYTES;
    snprintf(g_sp.sfoParam.title, sizeof(g_sp.sfoParam.title), SAVE_TITLE);
    snprintf(g_sp.sfoParam.savedataTitle, sizeof(g_sp.sfoParam.savedataTitle), "Save test %s", save_name);
    snprintf(g_sp.sfoParam.detail, sizeof(g_sp.sfoParam.detail),
             "Round trip of a 32 KiB blob through the system save dialog.\nThe icon is a screenshot made on the PSP.");
    g_sp.sfoParam.parentalLevel = 1;
    g_sp.icon0FileData.buf = g_icon;
    g_sp.icon0FileData.bufSize = (SceSize)g_icon_size;
    g_sp.icon0FileData.size = (SceSize)g_icon_size;
    g_sp.focus = PSP_UTILITY_SAVEDATA_FOCUS_LATEST;
    memcpy(g_sp.key, SAVE_KEY, sizeof(g_sp.key)); // the fix: no all-zero key with secureVersion 0
    g_sp.secureVersion = 0;
}

static const char *dialog_outcome(int r) {
    static char buf[32];
    if (r == 0) {
        return "ok";
    }
    if (r == 1) {
        return "cancelled";
    }
    if (r == DIALOG_TIMEOUT) {
        return "timeout";
    }
    snprintf(buf, sizeof(buf), "error 0x%08x", (unsigned)r);
    return buf;
}

// Runs the dialog until it closes; returns base.result, the InitStart error, or DIALOG_TIMEOUT.
static int run_dialog(int timeout_s) {
    if (g_dialog_stuck) {
        return DIALOG_TIMEOUT;
    }
    const int rc = sceUtilitySavedataInitStart(&g_sp);
    if (rc < 0) {
        return rc;
    }
    const uint64_t t0 = now_us();
    int frames = 0;
    for (;;) {
        gl_direct_begin();
        sceGuClearColor(0xFF402010);
        sceGuClear(GU_COLOR_BUFFER_BIT);
        gl_direct_end_sync();
        const int st = sceUtilitySavedataGetStatus();
        if (st == PSP_UTILITY_DIALOG_VISIBLE) {
            sceUtilitySavedataUpdate(1);
        } else if (st == PSP_UTILITY_DIALOG_QUIT) {
            sceUtilitySavedataShutdownStart();
        } else if (st == PSP_UTILITY_DIALOG_NONE) {
            break;
        }
        sceDisplayWaitVblankStart();
        sceGuSwapBuffers();
        if ((++frames & 15) == 0) {
            exit_checkpoint();
        }
        if (now_us() - t0 > (uint64_t)timeout_s * 1000000) {
            g_dialog_stuck = 1; // there is no abort for the save utility
            ui_repaint();
            return DIALOG_TIMEOUT;
        }
    }
    ui_repaint();
    return g_sp.base.result;
}

static void save_dir(char *out, size_t n, const char *save_name) {
    snprintf(out, n, SAVE_ROOT SAVE_GAME "%s", save_name);
}

// Removes this bench's save directory <game><save_name> (every file in it, then the folder),
// so a dialog always starts from "new data". Returns the rmdir result (0x80010002: there was none).
static int save_remove(const char *save_name) {
    char dir[160], f[160 + 1 + 256];
    save_dir(dir, sizeof(dir), save_name);
    const SceUID d = sceIoDopen(dir);
    if (d >= 0) {
        SceIoDirent e;
        memset(&e, 0, sizeof(e));
        while (sceIoDread(d, &e) > 0) {
            if (e.d_name[0] != '.' && !FIO_S_ISDIR(e.d_stat.st_mode)) {
                snprintf(f, sizeof(f), "%s/%s", dir, e.d_name);
                sceIoRemove(f);
            }
            memset(&e, 0, sizeof(e));
        }
        sceIoDclose(d);
    }
    return sceIoRmdir(dir);
}

static int read_file(const char *path, uint8_t *buf, int cap) {
    const SceUID fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (fd < 0) {
        return fd;
    }
    const int n = sceIoRead(fd, buf, (SceSize)cap);
    sceIoClose(fd);
    return n;
}

// What the firmware wrote for <save_name>: ICON0.PNG byte for byte, PARAM.SFO TITLE. Returns 1
// if both are right. (Replaces the owner's look at the dialog: the dialog shows these files.)
static int save_check_files(const char *tag, const char *save_name) {
    char dir[160], path[200], k[64];
    save_dir(dir, sizeof(dir), save_name);
    static uint8_t buf[64 * 1024] __attribute__((aligned(64)));
    snprintf(path, sizeof(path), "%s/ICON0.PNG", dir);
    const int n = read_file(path, buf, sizeof(buf));
    const int icon_ok = n == (int)g_icon_size && g_icon && memcmp(buf, g_icon, g_icon_size) == 0;
    snprintf(k, sizeof(k), "%s.icon0_on_card_bytes", tag);
    res_int(k, n);
    snprintf(k, sizeof(k), "%s.icon0_on_card_matches", tag);
    res_int(k, icon_ok);
    snprintf(path, sizeof(path), "%s/PARAM.SFO", dir);
    const int m = read_file(path, buf, sizeof(buf));
    char title[129] = "";
    const int found = m > 0 && sfo_find_str(buf, (size_t)m, "TITLE", title, sizeof(title)) == 0;
    snprintf(k, sizeof(k), "%s.sfo_title", tag);
    res_str(k, found ? title : (m < 0 ? "no PARAM.SFO" : "no TITLE"));
    return icon_ok && found && strcmp(title, SAVE_TITLE) == 0;
}

int save_setup(void) {
    res_prefix("sys.save.");
    ui_status("Save: making ICON0 from this screen");
    make_icon();
    res_int("icon0_png_bytes", (long long)g_icon_size);
    res_int("icon0_w", ICON_W);
    res_int("icon0_h", ICON_H);
    res_hex("icon0_crc", crc32_buf(g_icon, g_icon_size));
    res_str("game_name", SAVE_GAME);
    res_int("key_set", 1);
    res_int("secure_version", 0);
    if (!g_icon_size) {
        res_error("save: ICON0 encoding failed");
        return -1;
    }
    res_flush();
    return 0;
}

static int save_one(const char *tag, int mode, const char *save_name, int list, int timeout_s) {
    char k[64];
    blob_fill(g_blob, save_name);
    sp_init(mode, save_name, g_blob, list);
    bc_stage("sys.save.%s.save", tag);
    const int r = run_dialog(timeout_s);
    snprintf(k, sizeof(k), "%s.save_result", tag);
    res_hex(k, (uint32_t)r);
    snprintf(k, sizeof(k), "%s.save_outcome", tag);
    res_str(k, dialog_outcome(r));
    res_flush();
    return r;
}

// Loads <save_name> in `mode` and compares it with what blob_fill gives for the name the
// firmware reports back. Returns 1 if the data came back byte for byte.
static int load_one(const char *tag, int mode, const char *save_name, int list, int timeout_s) {
    char k[64];
    memset(g_back, 0, sizeof(g_back));
    sp_init(mode, save_name, g_back, list);
    bc_stage("sys.save.%s.load", tag);
    const int lr = run_dialog(timeout_s);
    snprintf(k, sizeof(k), "%s.load_result", tag);
    res_hex(k, (uint32_t)lr);
    snprintf(k, sizeof(k), "%s.load_outcome", tag);
    res_str(k, dialog_outcome(lr));
    snprintf(k, sizeof(k), "%s.load_size", tag);
    res_int(k, g_sp.dataSize);
    char loaded[20];
    snprintf(loaded, sizeof(loaded), "%s", g_sp.saveName);
    if (list) {
        snprintf(k, sizeof(k), "%s.loaded_slot", tag);
        res_str(k, loaded);
    }
    blob_fill(g_blob, loaded);
    int diff = 0;
    for (int i = 0; i < BLOB_BYTES; i++) {
        diff += g_back[i] != g_blob[i];
    }
    snprintf(k, sizeof(k), "%s.bytes_differing", tag);
    res_int(k, diff);
    res_flush();
    return lr == 0 && diff == 0 && g_sp.dataSize == BLOB_BYTES;
}

int save_auto_test(void) {
    res_prefix("sys.save.");
    ui_status("Save: automatic save + load (no dialog)");
    bc_stage("sys.save.auto.remove_old");
    res_hex("auto.remove_old_rc", (uint32_t)save_remove("AUTO"));
    const int r = save_one("auto", PSP_UTILITY_SAVEDATA_AUTOSAVE, "AUTO", 0, 30);
    const int files_ok = r == 0 && save_check_files("auto", "AUTO");
    const int ok = load_one("auto", PSP_UTILITY_SAVEDATA_AUTOLOAD, "AUTO", 0, 30) && r == 0;
    res_verdict("auto_roundtrip", ok, "save: auto save + load, bytes equal");
    res_verdict("files_ok", files_ok, "save: ICON0 + title written");
    res_flush();
    return ok;
}

int save_dialog_save(int timeout_s) {
    res_prefix("sys.save.");
    bc_stage("sys.save.dialog.remove_old");
    res_hex("dialog.remove_old_rc", (uint32_t)save_remove("DIALOG"));
    return save_one("dialog", PSP_UTILITY_SAVEDATA_SAVE, "DIALOG", 0, timeout_s);
}

int save_dialog_load(int timeout_s, int save_result) {
    res_prefix("sys.save.");
    const int ok = load_one("dialog", PSP_UTILITY_SAVEDATA_LOAD, "DIALOG", 0, timeout_s) && save_result == 0;
    res_verdict("dialog_roundtrip", ok, "save: dialog save + load, bytes equal");
    res_flush();
    return ok;
}

int save_confirm_is_cross(void) {
    int swap = 1;
    sceUtilityGetSystemParamInt(PSP_SYSTEMPARAM_ID_INT_BUTTON_SWAP, &swap);
    return swap != 0; // PSP_UTILITY_ACCEPT_CROSS = 1 (western), 0 = circle (Japan)
}

// The old subahibi_sys flow: auto, one SAVE/LOAD dialog pair, a LISTSAVE/LISTLOAD pair, the
// owner's look at the icon.
static void save_suite(void) {
    if (save_setup() != 0) {
        return;
    }
    save_auto_test();
    res_prefix("sys.save.");
    if (g_env.smoke) {
        res_str("dialog", "skipped: smoke mode (dialogs need the owner)");
        res_str("list", "skipped: smoke mode (dialogs need the owner)");
        res_flush();
        return;
    }
    ui_prompt("SAVE dialog next: choose YES to save. Then a LOAD dialog:");
    ui_prompt("choose YES to load it. Press CIRCLE to start.");
    ui_wait_button(PSP_CTRL_CIRCLE, 120 * 1000);
    save_dialog_load(180, save_dialog_save(180));
    res_prefix("sys.save.");
    ui_prompt("LIST dialogs next: pick any of the 3 slots and save,");
    ui_prompt("then load THE SAME slot. Press CIRCLE to start.");
    ui_wait_button(PSP_CTRL_CIRCLE, 120 * 1000);
    for (int i = 0; i < 3; i++) {
        save_remove(g_slots[i]);
    }
    // A list save writes the slot the owner picks, with the data blob_fill gives for the name
    // it carried in; rewrite it so the slot's content always matches its name.
    int r = save_one("list", PSP_UTILITY_SAVEDATA_LISTSAVE, "SLOT1", 1, 180);
    char saved[20];
    snprintf(saved, sizeof(saved), "%s", g_sp.saveName);
    res_str("list.saved_slot", saved);
    if (r == 0 && strcmp(saved, "SLOT1") != 0) {
        r = save_one("list_resave", PSP_UTILITY_SAVEDATA_AUTOSAVE, saved, 0, 30);
    }
    res_prefix("sys.save.");
    const int lok = load_one("list", PSP_UTILITY_SAVEDATA_LISTLOAD, saved, 1, 180) && r == 0;
    res_verdict("list_roundtrip", lok, "save: LISTSAVE/LISTLOAD round trip");
    ui_prompt("Did the dialogs show the small screenshot icon and the");
    ui_prompt("title 'Subahibi Stage 0'?  CIRCLE = yes   CROSS = no");
    const uint32_t b = ui_wait_button(PSP_CTRL_CIRCLE | PSP_CTRL_CROSS, 60 * 1000);
    res_str("owner_icon_check", b == PSP_CTRL_CIRCLE ? "icon and title shown" : (b ? "not shown" : "no answer"));
    res_flush();
}

// ---------------------------------------------------------------------------------------
// sleep / resume

#define CHUNK      (128 * 1024)
#define MAX_EVENTS 32

typedef struct {
    uint64_t sys_us;
    uint64_t rtc_us;
    uint32_t flags;
} PowerEvent;

static struct {
    char path[256];
    uint32_t file_bytes;
    volatile int stop;
    volatile int suspending;
    volatile int suspends, resumes;
    PowerEvent ev[MAX_EVENTS];
    volatile int n_ev;
    int register_rc;
    // reader
    uint64_t bytes, bytes_after_resume;
    int read_errors, read_errors_after_resume, open_errors, reopens, closes_on_suspend, wraps;
    int first_read_error, first_open_error;
    uint32_t mismatch_words;
    int lock_rc;
    // audio
    Blob mp3;
    Mp3Index ix;
    uint32_t off[512];
    uint16_t size[512];
    Mp3Codec *codec;
    RawStream raw;
    AudioOut out;
    int audio_paused;
    int audio_resumes;
    int probe_rc; // decode with the pre-sleep context after resume (first time)
    int reinit_rc;
    uint32_t audio_frames, audio_frames_after_resume;
    int write_errors_after_resume;
    int audio_ok;
} S;

static int16_t g_sbuf[2][1024 * 2] __attribute__((aligned(64)));

static inline uint32_t pattern_word(uint32_t i) {
    return i * 0x9E3779B1u ^ 0xA5A5F00Du;
}

static void power_event(uint32_t flags) {
    if (S.n_ev < MAX_EVENTS) {
        u64 tick = 0;
        sceRtcGetCurrentTick(&tick);
        S.ev[S.n_ev].sys_us = now_us();
        S.ev[S.n_ev].rtc_us = tick;
        S.ev[S.n_ev].flags = flags;
        S.n_ev++;
    }
}

static int power_callback(int unknown, int flags, void *common) {
    (void)unknown;
    (void)common;
    power_event((uint32_t)flags);
    if (flags & PSP_POWER_CB_SUSPENDING) {
        S.suspending = 1;
        S.suspends++;
    }
    if (flags & PSP_POWER_CB_RESUME_COMPLETE) {
        S.suspending = 0;
        S.resumes++;
    }
    return 0;
}

static int power_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    const int cb = sceKernelCreateCallback("bench_power", power_callback, NULL);
    S.register_rc = scePowerRegisterCallback(-1, cb);
    sceKernelSleepThreadCB();
    return 0;
}

static int reader_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    uint8_t *buf = (uint8_t *)memalign(64, CHUNK);
    if (!buf) {
        return 0;
    }
    uint32_t pos = 0;
    SceUID fd = -1;
    while (!S.stop) {
        if (S.suspending) {
            if (fd >= 0) {
                sceIoClose(fd);
                fd = -1;
                S.closes_on_suspend++;
            }
            sceKernelDelayThread(10 * 1000);
            continue;
        }
        if (fd < 0) {
            fd = sceIoOpen(S.path, PSP_O_RDONLY, 0);
            if (fd < 0) {
                if (S.open_errors++ == 0) {
                    S.first_open_error = fd;
                }
                sceKernelDelayThread(100 * 1000);
                continue;
            }
            sceIoLseek(fd, pos, PSP_SEEK_SET);
            S.reopens++;
        }
        const int lk = scePowerLock(0);
        if (lk < 0 && !S.lock_rc) {
            S.lock_rc = lk;
        }
        const int n = sceIoRead(fd, buf, CHUNK);
        if (lk >= 0) {
            scePowerUnlock(0);
        }
        if (n != CHUNK) {
            if (S.read_errors++ == 0) {
                S.first_read_error = n;
            }
            if (S.resumes > 0) {
                S.read_errors_after_resume++;
            }
            sceIoClose(fd);
            fd = -1;
            sceKernelDelayThread(50 * 1000);
            continue;
        }
        const uint32_t *w = (const uint32_t *)buf;
        for (uint32_t i = 0; i < CHUNK / 4; i++) {
            S.mismatch_words += w[i] != pattern_word(pos / 4 + i);
        }
        S.bytes += CHUNK;
        if (S.resumes > 0) {
            S.bytes_after_resume += CHUNK;
        }
        pos += CHUNK;
        if (pos >= S.file_bytes) {
            pos = 0;
            sceIoLseek(fd, 0, PSP_SEEK_SET);
            S.wraps++;
        }
    }
    if (fd >= 0) {
        sceIoClose(fd);
    }
    free(buf);
    return 0;
}

static int sleep_audio_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    int b = 0;
    while (!S.stop) {
        if (S.suspending) {
            S.audio_paused = 1;
            sceKernelDelayThread(10 * 1000);
            continue;
        }
        if (S.audio_paused) {
            S.audio_paused = 0;
            S.audio_resumes++;
            const int f = S.raw.next_frame < S.ix.count ? S.raw.next_frame : 0;
            const int probe = mp3c_decode(S.codec, S.mp3.data + S.ix.offset[f], S.ix.size[f]);
            if (S.audio_resumes == 1) {
                S.probe_rc = probe;
            }
            // Policy: always rebuild the decoder after a resume, then continue in place.
            mp3c_close(S.codec);
            const int rr = mp3c_open(S.codec);
            if (S.audio_resumes == 1) {
                S.reinit_rc = rr;
            }
            raw_seek(&S.raw, S.raw.pos);
        }
        int16_t *out = g_sbuf[b];
        b ^= 1;
        raw_read(&S.raw, out, 1024);
        const int rc = aout_write(&S.out, out);
        if (rc < 0 && S.resumes > 0) {
            S.write_errors_after_resume++;
            aout_close(&S.out);
            aout_open(&S.out, 0, 1024);
        }
        S.audio_frames += 1024;
        if (S.resumes > 0) {
            S.audio_frames_after_resume += 1024;
        }
    }
    return 0;
}

static void sleep_cleanup(void) {
    S.stop = 1;
    sceKernelDelayThread(100 * 1000);
    sceIoRemove(S.path);
}

static int write_stream_file(void) {
    uint32_t *buf = (uint32_t *)memalign(64, CHUNK);
    if (!buf) {
        return -1;
    }
    const SceUID fd = sceIoOpen(S.path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    if (fd < 0) {
        free(buf);
        return fd;
    }
    int rc = 0;
    for (uint32_t pos = 0; pos < S.file_bytes; pos += CHUNK) {
        for (uint32_t i = 0; i < CHUNK / 4; i++) {
            buf[i] = pattern_word(pos / 4 + i);
        }
        const int w = sceIoWrite(fd, buf, CHUNK);
        if (w != CHUNK) {
            rc = w < 0 ? w : -1;
            break;
        }
        exit_checkpoint();
    }
    sceIoClose(fd);
    free(buf);
    return rc;
}

// Owner-facing instruction of the sleep test (check2): the full-screen page.
static void sleep_page(int left_s) {
    static const char *const lines[] = {
        "",
        "1. Slide the POWER switch UP",
        "   briefly and release.",
        "   The screen turns off.",
        "2. Wait 5 seconds.",
        "3. Slide POWER UP again.",
        "The test continues by itself.",
        "",
        "Do not hold POWER up: about",
        "3 seconds turns the PSP off.",
        "Never slide it DOWN (HOLD).",
    };
    char footer[40];
    snprintf(footer, sizeof(footer), "Time left: %d s", left_s);
    ui_page("YOUR TURN: SLEEP TEST", lines, (int)(sizeof(lines) / sizeof(lines[0])), footer);
}

// Streams a file and plays a tone while the owner suspends and resumes the PSP. timeout_s:
// how long to wait for a suspend before recording a skip. page: show the full-screen
// instruction with a countdown (check2) instead of the prompt lines (subahibi_sys, which also
// lets TRIANGLE skip).
void sleep_test(int timeout_s, int page) {
    res_prefix("sys.sleep.");
    const Params *P = media_params();
    memset(&S, 0, sizeof(S));
    S.file_bytes = (g_env.smoke ? 2u : 16u) * 1024 * 1024;
    snprintf(S.path, sizeof(S.path), "%ssleeptest.bin", g_env.dir);
    exit_set_cleanup(sleep_cleanup);
    ui_status("Sleep test: writing a %u MiB stream file", (unsigned)(S.file_bytes >> 20));
    const int wrc = write_stream_file();
    res_hex("write_rc", (uint32_t)wrc);
    S.ix.offset = S.off;
    S.ix.size = S.size;
    S.ix.cap = 512;
    int arc = P ? media_load_param(P, "bgm_a.file", &S.mp3) : -1;
    if (arc == 0) {
        arc = mp3_index_build(&S.ix, S.mp3.data, S.mp3.size);
    }
    S.codec = (Mp3Codec *)memalign(64, sizeof(Mp3Codec));
    if (arc == 0 && S.codec) {
        arc = mp3c_open(S.codec);
    }
    if (arc == 0) {
        raw_init(&S.raw, S.codec, S.mp3.data, &S.ix, 2);
        const int64_t d = S.ix.enc_delay + MP3_DECODER_DELAY;
        S.raw.loop_start = d;
        S.raw.loop_end = d + params_int(P, "bgm_a.samples", 0);
        raw_seek(&S.raw, d);
        arc = aout_open(&S.out, 0, 1024);
        arc = arc < 0 ? arc : 0;
    }
    res_hex("audio_setup_rc", (uint32_t)arc);
    if (wrc != 0 || arc != 0) {
        res_error("sleep: setup failed (stream file or audio)");
        return;
    }
    bc_stage("sys.sleep.threads");
    const SceUID pth = sceKernelCreateThread("bench_power", power_thread, 0x11, 0x1000, PSP_THREAD_ATTR_USER, NULL);
    sceKernelStartThread(pth, 0, NULL);
    const SceUID rth = sceKernelCreateThread("bench_reader", reader_thread, 0x18, 0x4000, PSP_THREAD_ATTR_USER, NULL);
    sceKernelStartThread(rth, 0, NULL);
    const SceUID ath =
        sceKernelCreateThread("bench_saudio", sleep_audio_thread, 0x12, 0x4000, PSP_THREAD_ATTR_USER, NULL);
    sceKernelStartThread(ath, 0, NULL);

    const char *status = NULL;
    if (g_env.smoke) {
        sceKernelDelayThread(2 * 1000 * 1000);
        status = "skipped: smoke mode (PPSSPPHeadless cannot suspend); streamed and played 2 s";
    } else {
        static char skip_reason[64];
        snprintf(skip_reason, sizeof(skip_reason), "skipped: no suspend within %d s", timeout_s);
        bc_stage("sys.sleep.waiting_for_owner");
        if (page) {
            ui_banner_turn("put the PSP to sleep and wake it (see the page)");
            sleep_page(timeout_s);
        } else {
            ui_prompt("SLEEP TEST: a file streams and a tone plays.");
            ui_prompt("1. Slide POWER up briefly (under 3 s): it sleeps.");
            ui_prompt("2. Wait about 5 s. 3. Slide POWER up again: wake.");
            ui_prompt("Ends 10 s after waking. TRIANGLE = skip.");
        }
        const uint64_t t0 = now_us();
        uint64_t woke_at = 0, last_status = 0;
        int seen_resumes = 0, seen_suspends = 0, last_left = timeout_s;
        for (;;) {
            if (S.suspends > seen_suspends) {
                seen_suspends = S.suspends;
                ui_status("Going to sleep (%d)", seen_suspends);
            }
            if (S.resumes > seen_resumes) {
                seen_resumes = S.resumes;
                woke_at = now_us();
                if (page) {
                    ui_banner_auto("checking after the wake-up for 10 s");
                }
                ui_repaint();
                ui_status("Woke up (%d). Checking for 10 s...", seen_resumes);
            }
            if (woke_at && now_us() - woke_at > 10 * 1000000ull) {
                break;
            }
            // Once a suspend has begun, the resume is waited for (up to 2 more minutes of awake
            // time, in case its callback never comes).
            const int left = timeout_s - (int)((now_us() - t0) / 1000000ull);
            if (!woke_at && left <= (S.suspends ? -120 : 0)) {
                status = S.suspends ? "skipped: suspended, but no resume event" : skip_reason;
                break;
            }
            if (page && !woke_at && left != last_left) {
                last_left = left;
                ui_page_footer("Time left: %d s", left > 0 ? left : 0);
            }
            if (!page && (ui_poll_buttons() & PSP_CTRL_TRIANGLE)) {
                status = woke_at ? NULL : "skipped: owner pressed TRIANGLE";
                break;
            }
            if (now_us() - last_status > 3000000ull) {
                last_status = now_us();
                ui_status("  read %u MiB, errors %d, mismatches %u, sleeps %d", (unsigned)(S.bytes >> 20),
                          S.read_errors, (unsigned)S.mismatch_words, S.suspends);
            }
            exit_checkpoint();
            sceKernelDelayThread(50 * 1000);
        }
        ui_repaint();
    }
    bc_stage("sys.sleep.stop_threads");
    S.stop = 1;
    SceUInt timeout = 3 * 1000 * 1000;
    const int rend = sceKernelWaitThreadEnd(rth, &timeout);
    timeout = 3 * 1000 * 1000;
    const int aend = sceKernelWaitThreadEnd(ath, &timeout);

    // Results first: if a thread is stuck after the resume, the cleanup below may hang too.
    res_hex("reader_end_rc", (uint32_t)rend);
    res_hex("audio_end_rc", (uint32_t)aend);
    res_hex("power_callback_rc", (uint32_t)S.register_rc);
    res_int("suspends", S.suspends);
    res_int("resumes", S.resumes);
    res_int("events", S.n_ev);
    for (int i = 0; i < S.n_ev && i < 12; i++) {
        char k[48];
        snprintf(k, sizeof(k), "event%d.flags", i);
        res_hex(k, S.ev[i].flags);
        snprintf(k, sizeof(k), "event%d.sys_ms", i);
        res_int(k, (long long)(S.ev[i].sys_us / 1000));
        snprintf(k, sizeof(k), "event%d.rtc_ms", i);
        res_int(k, (long long)(S.ev[i].rtc_us / 1000));
    }
    res_int("read_mib", (long long)(S.bytes >> 20));
    res_int("read_mib_after_resume", (long long)(S.bytes_after_resume >> 20));
    res_int("read_errors", S.read_errors);
    res_int("read_errors_after_resume", S.read_errors_after_resume);
    res_hex("first_read_error", (uint32_t)S.first_read_error);
    res_int("open_errors", S.open_errors);
    res_hex("first_open_error", (uint32_t)S.first_open_error);
    res_int("reopens", S.reopens);
    res_int("closes_on_suspend", S.closes_on_suspend);
    res_int("wraps", S.wraps);
    res_int("mismatch_words", (long long)S.mismatch_words);
    res_hex("power_lock_rc", (uint32_t)S.lock_rc);
    res_int("audio.frames", S.audio_frames);
    res_int("audio.frames_after_resume", S.audio_frames_after_resume);
    res_int("audio.resumes_seen", S.audio_resumes);
    res_hex("audio.old_context_probe_rc", (uint32_t)S.probe_rc);
    res_hex("audio.reinit_rc", (uint32_t)S.reinit_rc);
    res_int("audio.decode_errors", S.raw.decode_errors);
    res_int("audio.write_errors_after_resume", S.write_errors_after_resume);
    res_int("audio.late", S.out.late);
    res_verdict("stream_ok", S.bytes >= 2u * 1024 * 1024 && S.mismatch_words == 0, "sleep: streamed data verified");
    if (status) {
        res_str("status", status);
    } else {
        res_str("status", "measured");
        res_verdict("survives_sleep",
                    S.resumes >= 1 && S.mismatch_words == 0 && S.bytes_after_resume >= 4u * 1024 * 1024 &&
                        S.audio_frames_after_resume >= 44100u * 5 && S.reinit_rc == 0,
                    "sleep: reads and audio resume");
    }
    res_flush();
    bc_stage("sys.sleep.cleanup");
    sleep_cleanup();
    exit_set_cleanup(NULL);
    SceIoStat st;
    res_int("file_removed", sceIoGetstat(S.path, &st) < 0);
    res_flush();
    if (aend >= 0) {
        aout_close(&S.out);
        mp3c_close(S.codec);
    }
    media_free(&S.mp3);
}

void sys_suite(void) {
    res_prefix("sys.");
    int rc = av_load_module(PSP_MODULE_AV_AVCODEC, "avcodec");
    if (rc != 0) {
        res_error("sys: avcodec did not load");
        return;
    }
    ge_init();
    save_suite();
    exit_checkpoint();
    sleep_test(180, 0);
}
