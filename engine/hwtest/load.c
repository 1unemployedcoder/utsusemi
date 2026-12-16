// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the VAG file's 48-byte header before its 16-byte ADPCM blocks (converter/src/utsusemi/psp/vag.py).
// The load check3.md's timing items run beside (hw.h): the engine's mixer (snd, audio, the us_audio thread) playing
// two looping SAS clips (sasloop.vag) and, with the converted package on the card, two of its looping music streams
// read through the loader (audio's stream path: header, frame index and frames on the loader's audio ring), and a
// thread with the loader's identity reading 64 KiB chunks back to back through io (the worst case of the loader's
// traffic, beside the loader's own reads). The owner's items run first: they turn the load's sounds off (its clip
// is also their sound cue) and the next timing item turns them on again; the ear and eye item starts on snd as boot
// leaves it (re-created under the parked mixer: whatever item 10 and the probes did with its decoders and SAS); the
// sleep test suspends the mixer and the loader as the runtime does (system.md section 3) and resumes them, so the
// items after it keep their load and the package.

#include <stdio.h>
#include <string.h>

#include <pspaudio.h>

#include "audio/audio.h"
#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "hw.h"
#include "io/io.h"
#include "loader/loader.h"
#include "snd/snd.h"
#include "sys/sys.h"

#define VAG_HEAD       48u
#define ADPCM          16u
#define PATH           192u
#define NO_LOOP        0xFFFFFFFFu
#define CHUNK          US_IO_CHUNK_BYTES
#define CUE_CHAN       7u // the sound cue's SE channel (the load's clips take 0 and 1, item 7's samples 0 to 3)
#define CUE_MS         400u
#define CUE_GAP        2600u
#define RESUME_TRIES   10u   // the loader's reopens after a sleep at most
#define RESUME_WAIT_MS 500u  // between them
#define STOP_WAIT_MS   2000u // hw_load_hush's wait for the mixer to park
#define STOP_STEP_MS   5u    // the waits' step

static struct {
    bool snd_up;
    bool snd_failed; // its init failed: recorded once, never tried again
    bool audio_up;
    bool running;
    bool media;        // the load's clip is there (sasloop.vag)
    bool load_on;      // the load's sounds play
    bool quieted;      // hw_load_quiet turned them off once
    uint32_t picks[2]; // the load's music streams (0: none)
    bool stats_put;
    bool mixer_none; // "c3.load.mixer=none" recorded
    bool hushed;     // hw_load_hush parked the mixer
    us_audio_sound_t clip;
    // the reader: started by main, stopped by main through reader_stop, which the reader polls; main stores
    // reader_stop (release) and reads the rest after reader_done (acquire), which the reader stores last
    uint32_t reader_stop;
    uint32_t reader_done;
    uint32_t reader_chunks;
    uint32_t reader_errors;
    bool reader;
    us_dma_buf_t chunk; // the reader's buffer
    uint32_t size;      // the file's bytes: the reader wraps before its end
    char path[PATH];
} s;

bool hw_file_load(const char *name, us_dma_buf_t *out, uint32_t *bytes) {
    char path[PATH];
    (void)snprintf(path, sizeof path, "%s/%s", hw_data_dir(), name);
    FILE *f = fopen(path, "rb");
    if (f == NULL) { // a link run's media from the Mac's folder
        (void)snprintf(path, sizeof path, "%s/%s", hw_dir(), name);
        f = fopen(path, "rb");
    }
    if (f == NULL) {
        return false;
    }
    (void)fseek(f, 0, SEEK_END);
    const long n = ftell(f);
    (void)fseek(f, 0, SEEK_SET);
    if (n <= 0) {
        (void)fclose(f);
        return false;
    }
    *out = hw_take((uint32_t)n);
    *bytes = (uint32_t)fread(out->ptr, 1, (size_t)n, f);
    (void)fclose(f);
    us_sys_dma_to_device(out, 0, out->bytes);
    return *bytes == (uint32_t)n;
}

static bool make_clip(void) {
    us_dma_buf_t file;
    uint32_t bytes = 0;
    if (!hw_file_load("sasloop.vag", &file, &bytes) || bytes <= VAG_HEAD + ADPCM) {
        return false;
    }
    const uint32_t blocks = (bytes - VAG_HEAD) / ADPCM;
    us_dma_buf_t clip;
    if (!us_audio_clip_alloc(blocks * ADPCM, &clip)) {
        return false;
    }
    memcpy(clip.ptr, (const uint8_t *)file.ptr + VAG_HEAD, blocks * ADPCM);
    s.clip = (us_audio_sound_t){.asset = 9u, .clip = {.left = clip, .blocks = blocks, .loop = true}};
    return true;
}

bool hw_snd_start(void) {
    if (s.snd_up || s.snd_failed) {
        return s.snd_up;
    }
    if (hw_seed("c3.load.src_held", 0u) != 0u) { // a previous program's SRC channel still reserved
        (void)sceAudioSRCChReserve((int)US_BUDGET_AUDIO_GRAIN_SAMPLES, (int)US_BUDGET_AUDIO_MIX_RATE_HZ, 2);
    }
    hw_stage("snd init");
    const us_err_t err = us_snd_init(hw_arena_snd());
    hw_put("c3.load.snd_init", us_err_name(err));
    // a module load's raw code is sys's (us_sys_module_load), the decoders' and the channel's snd's: the bench's first
    // try recorded snd's, 0, for its module load (ruling LR-178)
    const int32_t raw = err == US_E_MODULE_LOAD ? us_sys_last_firmware_code() : us_snd_last_firmware_code();
    hw_put_x("c3.load.snd_init_raw", (uint32_t)raw);
    if (err != US_OK) {
        hw_put("c3.load.snd", "failed: the items that need it are skipped (a previous program's modules or SRC channel "
                              "still held? the link run lists the modules it found: tools/psp.sh run's `left`)");
        hw_put("c3.load.snd_term", us_err_name(us_snd_term())); // what the failed init took, given back
        hw_flush();
        s.snd_failed = true;
        return false;
    }
    s.snd_up = true;
    return true;
}

bool hw_load_can_mix(uint32_t item) {
    if (hw_snd_start()) {
        return true;
    }
    char k[24];
    (void)snprintf(k, sizeof k, "c3.item%lu", (unsigned long)item);
    hw_skip(k, "no mixer for the load (snd init failed)");
    hw_branch(item, "open", "no mixer for the load (snd init failed: c3.load.snd_init)");
    hw_flush();
    return false;
}

// The music streams of the load: up to two looping streams of the package's music class (one twice when it has one),
// on music channels 0 and 1 through audio's stream path (the loader reads them). Without a package, none.
static void pick_streams(void) {
    if (!hw_pkg_up()) {
        hw_put("c3.load.streams", "none: no converted package on the card");
        return;
    }
    uint32_t found = 0;
    const uint32_t n = us_pack_count(US_ASSET_CLASS_MUSIC);
    for (uint32_t i = 0; i < n && found < 2u; i++) {
        const uint32_t id = US_PACK_ID(US_ASSET_CLASS_MUSIC, i);
        us_asset_stream_t h;
        if (hw_pkg_stream(id, &h) && h.loop_start != NO_LOOP) {
            s.picks[found++] = id;
        }
    }
    if (found == 0u) {
        hw_put("c3.load.streams", "none: the package has no looping music stream");
        return;
    }
    s.picks[1] = found == 2u ? s.picks[1] : s.picks[0];
    hw_put("c3.load.streams", found == 2u ? "two looping music streams of the package"
                                          : "one looping music stream of the package, on two channels");
}

// The load's sounds: the clip on SE channels 0 and 1, the streams on music channels 0 and 1, all at half level.
static void play_load(void) {
    us_audio_play(US_AUDIO_SE, 0, &s.clip, US_AUDIO_LEVEL_FULL / 2u, 0, -256);
    us_audio_play(US_AUDIO_SE, 1, &s.clip, US_AUDIO_LEVEL_FULL / 2u, 0, 256);
    for (uint32_t c = 0; c < 2u && s.picks[c] != 0u; c++) {
        us_audio_sound_t snd = {.asset = s.picks[c], .stream = true};
        US_ASSERT(us_pack_locate(s.picks[c], &snd.mp3.asset) == US_OK);
        us_audio_play(US_AUDIO_MUSIC, c, &snd, US_AUDIO_LEVEL_FULL / 2u, 0, c == 0u ? -256 : 256);
    }
    s.load_on = true;
}

bool hw_snd_up(void) {
    return s.snd_up;
}

bool hw_audio_running(void) {
    return s.running;
}

static void reader(void *arg) {
    (void)arg;
    us_io_file_t f;
    if (us_io_open_held(s.path, &f) != US_OK) { // read beside the loader: never one of the packs' descriptors
        s.reader_errors++;
        US_STORE_REL(&s.reader_done, 1u);
        return;
    }
    uint32_t off = 0;
    while (US_LOAD_ACQ(&s.reader_stop) == 0u) {
        const us_err_t err = us_io_read(f, off, &s.chunk, 0, CHUNK);
        s.reader_chunks += err == US_OK ? 1u : 0u;
        s.reader_errors += err == US_OK ? 0u : 1u;
        off = off + 2u * CHUNK <= s.size ? off + CHUNK : 0u;
    }
    us_io_close(f);
    US_STORE_REL(&s.reader_done, 1u);
}

// Brings snd and the mixer up once (its thread only with the load's clip there), its sounds not yet playing; false
// when snd's init failed (no mixer: recorded once).
static bool mixer_up(void) {
    if (s.audio_up) {
        return true;
    }
    if (!hw_snd_start()) {
        if (!s.mixer_none) {
            hw_put("c3.load.mixer", "none: snd init failed");
        }
        s.mixer_none = true;
        return false;
    }
    hw_stage("audio init");
    US_ASSERT(us_audio_init(hw_arena_audio()) == US_OK);
    s.media = make_clip();
    hw_put("c3.load.media", s.media ? "sasloop.vag" : "missing: run without the mixer's load");
    s.audio_up = true;
    if (s.media) {
        const us_sys_thread_desc_t d = {US_BUDGET_THREAD_US_AUDIO_NAME, US_BUDGET_THREAD_US_AUDIO_PRIORITY,
                                        US_BUDGET_THREAD_US_AUDIO_STACK_BYTES};
        us_sys_thread_t th;
        US_ASSERT(us_sys_thread_start(&d, us_audio_thread, NULL, &th) == US_OK);
        s.running = true;
        pick_streams();
    }
    return true;
}

void hw_load_start(bool mixer, bool with_reader) {
    if (mixer && s.audio_up && !s.running) {
        hw_put("c3.load.mixer", "halted earlier in this run: no mixer load");
    }
    if (mixer && mixer_up()) {
        if (s.running && !s.load_on) {
            if (s.quieted) {
                hw_put("c3.load.sounds", "on again after the owner's items");
            }
            play_load();
        }
    }
    if (with_reader && !s.reader) {
        hw_stage("load reader start");
        if (s.chunk.ptr == NULL) {
            s.chunk = hw_take(CHUNK);
        }
        // the card's file: item 8's pack file, else the program on the card; a data folder with neither (a link run
        // whose card holds no Check 3 folder) has no reader, recorded (ruling LR-169: it asserted a file was there)
        char probe[PATH];
        (void)snprintf(probe, sizeof probe, "%s/c3pack.bin", hw_data_dir());
        FILE *f = fopen(probe, "rb");
        const bool pack = f != NULL;
        (void)snprintf(s.path, sizeof s.path, "%s/%s", hw_data_dir(), pack ? "c3pack.bin" : "EBOOT.PBP");
        f = f != NULL ? f : fopen(s.path, "rb");
        s.size = 0;
        if (f != NULL) {
            (void)fseek(f, 0, SEEK_END);
            const long n = ftell(f);
            s.size = n > 0 ? (uint32_t)n : 0u;
            (void)fclose(f);
        }
        if (s.size < CHUNK) {
            hw_put("c3.load.reader_file", "none: the data folder holds no c3pack.bin or EBOOT.PBP of a chunk");
            hw_flush();
            return;
        }
        hw_put("c3.load.reader_file", pack ? "c3pack.bin" : "EBOOT.PBP (small: the card's cache may serve it)");
        US_STORE_REL(&s.reader_stop, 0u);
        US_STORE_REL(&s.reader_done, 0u);
        const us_sys_thread_desc_t d = {US_BUDGET_THREAD_US_LOADER_NAME, US_BUDGET_THREAD_US_LOADER_PRIORITY,
                                        US_BUDGET_THREAD_US_LOADER_STACK_BYTES};
        us_sys_thread_t th;
        US_ASSERT(us_sys_thread_start(&d, reader, NULL, &th) == US_OK);
        s.reader = true;
    }
    hw_flush();
}

void hw_load_reader_stop(void) {
    if (!s.reader) {
        return;
    }
    US_STORE_REL(&s.reader_stop, 1u);
    while (US_LOAD_ACQ(&s.reader_done) == 0u) {
        hw_tick();
        us_sys_sleep_us(10000u);
    }
    hw_put_u("c3.load.reader_chunks", s.reader_chunks);
    hw_put_u("c3.load.reader_errors", s.reader_errors);
    s.reader = false;
}

// The mixer's counts since it started (written once: when it halts, or at the run's end).
static void audio_stats(void) {
    if (!s.audio_up || s.stats_put) {
        return;
    }
    s.stats_put = true;
    const us_audio_stats_t st = us_audio_stats();
    hw_put_u("c3.load.audio.grains", st.grains);
    hw_put_u("c3.load.audio.underruns", st.underruns);
    hw_put_u("c3.load.audio.late_grains", st.late_grains);
    hw_put_u("c3.load.audio.max_grain_us", st.max_grain_us);
    hw_put_u("c3.load.audio.decode_errors", st.decode_errors);
}

void hw_load_report(void) {
    audio_stats();
}

void hw_load_quiet(void) {
    (void)mixer_up(); // without a mixer nothing plays
    if (s.running && s.load_on) {
        us_audio_stop_all();
    }
    s.load_on = false;
    s.quieted = true;
}

void hw_load_fresh(void) {
    hw_load_quiet();
    if (!s.running) {
        return;
    }
    us_audio_suspend(); // parked, every sound stopped: snd is re-created under it as a resume does
    while (!us_audio_parked()) {
        hw_tick();
        us_sys_sleep_us(5000u);
    }
    hw_put("c3.load.fresh", us_err_name(us_snd_resume()));
    us_audio_resume();
}

uint32_t hw_wait_cued(uint32_t mask) {
    const bool cue = s.running && s.media;
    uint32_t b = 0;
    do {
        if (cue) {
            us_audio_play(US_AUDIO_SE, CUE_CHAN, &s.clip, US_AUDIO_LEVEL_FULL, 0, 0);
        }
        b = hw_wait_button(mask, CUE_MS);
        if (cue) {
            us_audio_stop(US_AUDIO_SE, CUE_CHAN, 0u);
        }
        b = b != 0u ? b : hw_wait_button(mask, CUE_GAP);
    } while (b == 0u && !hw_pad_scripted());
    return b;
}

void hw_load_suspend(void) {
    if (s.running) {
        us_audio_suspend();
        while (!us_audio_parked()) {
            hw_tick();
            us_sys_sleep_us(5000u);
        }
    }
    if (hw_pkg_up()) {
        us_loader_suspend();
        while (!us_loader_state().settled) {
            hw_tick();
            us_sys_sleep_us(5000u);
        }
    }
}

us_err_t hw_load_resume(bool snd_resumed) {
    us_err_t err = US_OK;
    // the reopen may fail while the card comes back after a wake: asked again (the runtime's retry screen's press)
    for (uint32_t tries = 1; hw_pkg_up(); tries++) {
        us_loader_resume();
        us_loader_state_t st = us_loader_state();
        while (!st.settled) {
            hw_tick();
            us_sys_sleep_us(5000u);
            st = us_loader_state();
        }
        err = st.phase == US_LOADER_RUNNING ? US_OK : st.err;
        if (err == US_OK || tries == RESUME_TRIES) {
            hw_put_u("c3.load.resume_tries", tries);
            break;
        }
        for (uint32_t i = 0; i < RESUME_WAIT_MS / 20u; i++) {
            hw_tick();
            us_sys_sleep_us(20000u);
        }
    }
    if (s.running) {
        if (!snd_resumed) {
            const us_err_t e = us_snd_resume(); // every SAS voice silent and free before the mixer goes on
            err = err == US_OK ? e : err;
        }
        us_audio_resume();
    }
    return err;
}

// Waits until done() holds, at most `wait_ms`; whether it held.
static bool wait_until(bool (*done)(void), uint32_t wait_ms) {
    for (uint32_t waited = 0; !done(); waited += STOP_STEP_MS) {
        if (waited >= wait_ms) {
            return false;
        }
        hw_tick();
        us_sys_sleep_us(STOP_STEP_MS * 1000u);
    }
    return true;
}

static bool reader_done(void) {
    return US_LOAD_ACQ(&s.reader_done) != 0u;
}

static bool loader_settled(void) {
    return us_loader_state().settled;
}

void hw_load_hush(void) {
    hw_load_reader_stop();
    if (s.running && !s.hushed) {
        us_audio_suspend(); // parked: it mixes and outputs nothing until hw_load_unhush
        s.hushed = wait_until(us_audio_parked, STOP_WAIT_MS);
        hw_put("c3.load.hushed", s.hushed ? "parked" : "not parked: the mixer did not park");
    }
}

void hw_load_unhush(void) {
    if (s.hushed) { // as hw_load_fresh: snd re-created under the parked mixer, which re-keys and re-seeks
        hw_put("c3.load.unhushed", us_err_name(us_snd_resume()));
        us_audio_resume();
        s.hushed = false;
    }
}

bool hw_load_stop(uint32_t wait_ms) {
    bool ok = true;
    const char *v = "none";
    if (s.running) { // the mixer returns after its grain: no decode or output of its runs after
        audio_stats();
        us_audio_halt();
        const bool halted = wait_until(us_audio_halted, wait_ms);
        v = halted ? "halted" : "still running";
        ok = halted;
        s.running = !halted;
    }
    hw_put("c3.link.stop.mixer", v);
    v = "none";
    if (s.reader) { // its read ends, its file closed
        US_STORE_REL(&s.reader_stop, 1u);
        const bool stopped = wait_until(reader_done, wait_ms);
        v = stopped ? "stopped" : "still reading";
        ok = ok && stopped;
        s.reader = !stopped;
    }
    hw_put("c3.link.stop.reader", v);
    v = "none";
    if (hw_pkg_up()) { // the loader finishes its chunk, closes every file and parks (system.md section 3)
        us_loader_suspend();
        const bool settled = wait_until(loader_settled, wait_ms);
        v = settled ? "files closed" : "still reading";
        ok = ok && settled;
    }
    hw_put("c3.link.stop.loader", v);
    hw_flush();
    return ok;
}

void hw_audio_halt(void) {
    if (!s.running) {
        return;
    }
    audio_stats();
    us_audio_halt();
    while (!us_audio_halted()) {
        hw_tick();
        us_sys_sleep_us(10000u);
    }
    s.running = false;
}
