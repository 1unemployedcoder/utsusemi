// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: the Memory Stick's devctl 0x02425818 answers its cluster counts and sizes (the free space;
// the pspdev community's documentation of the ms0: device, read from the firmware's answers, no code).
// The system regression probes on the PSP (testing.md T-HW-REG; ruling LR-9): the save utility's result when the card
// is full (US_E_SAVE_FULL stays unreturned until this code is known), run where the card is nearly full already: a
// filler file takes all but a little of the free space, an automatic save of a record larger than what is left
// records the utility's error and raw code, and the filler is deleted (nothing else is written: a save that fails
// writes nothing). On a card with more free space than the filler may take within the probe's time, it records the
// free space and skips. VFPU against its C twin: the engine holds no VFPU code yet (architecture.md: base/psp/vfpu.c
// may hold it), so there is nothing to compare; recorded.

#include <stdio.h>
#include <string.h>

#include <pspiofilemgr.h>

#include "dlg/dlg.h"
#include "gpu/gpu.h"
#include "hw.h"

#define MS_CAPACITY  0x02425818u // the Memory Stick's capacity devctl
#define FILL_MAX_MIB 512u        // the most the filler writes (about a minute on the card)
#define LEFT_KIB     256u        // what the filler leaves free
#define RECORD_BYTES (1u << 20)  // the save's record: more than what is left
#define CHUNK        (1u << 20)
#define DIALOG_MS    60000u

// The card's free space in KiB, or 0 when the device does not answer.
static uint32_t free_kib(void) {
    struct {
        uint32_t clusters;
        uint32_t free_clusters;
        uint32_t max_sectors;
        uint32_t sector_bytes;
        uint32_t sectors_per_cluster;
    } cap;
    memset(&cap, 0, sizeof cap);
    void *arg = &cap;
    if (sceIoDevctl("ms0:", MS_CAPACITY, &arg, sizeof arg, NULL, 0) < 0) {
        return 0u;
    }
    return (uint32_t)((uint64_t)cap.free_clusters * cap.sectors_per_cluster * cap.sector_bytes / 1024u);
}

static void card_full(void) {
    const uint32_t kib = hw_measure("reg.dlg.free_kib", free_kib());
    if (kib == 0u || kib > FILL_MAX_MIB * 1024u) {
        hw_skip("reg.dlg.card_full", "the card has too much free space to fill within the probe (optional: run "
                                     "the probe on a card with at most 512 MiB free)");
        return;
    }
    char path[192];
    (void)snprintf(path, sizeof path, "%s/c3fill.bin", hw_data_dir());
    hw_stage("reg dlg filler");
    const uint32_t mark = hw_mark();
    const us_dma_buf_t chunk = hw_take(CHUNK);
    memset(chunk.ptr, 0xA5, CHUNK);
    FILE *f = fopen(path, "wb");
    uint64_t left = kib > LEFT_KIB ? (uint64_t)(kib - LEFT_KIB) * 1024u : 0u;
    uint32_t written_mib = 0;
    while (f != NULL && left > 0u) {
        const uint32_t n = left < CHUNK ? (uint32_t)left : CHUNK;
        if (fwrite(chunk.ptr, 1, n, f) != n) {
            break;
        }
        left -= n;
        written_mib += n == CHUNK ? 1u : 0u;
        hw_tick();
    }
    if (f != NULL) {
        (void)fclose(f);
    }
    hw_put_u("reg.dlg.filler_mib", written_mib);
    hw_put_u("reg.dlg.free_kib_after", free_kib());
    hw_stage("reg dlg save on a full card");
    const us_dlg_save_t req = {.mode = US_DLG_AUTOSAVE,
                               .game = "UTSC30000",
                               .name = "C3FULL",
                               .data = chunk.ptr,
                               .data_bytes = RECORD_BYTES,
                               .title = "Utsusemi Check 3",
                               .subtitle = "card full test",
                               .detail = "safe to delete"};
    us_dlg_save_start(&req);
    us_dlg_result_t res;
    memset(&res, 0, sizeof res);
    const uint64_t t0 = hw_now_us();
    bool running = true;
    while (running && hw_now_us() - t0 < (uint64_t)DIALOG_MS * 1000u) {
        us_gpu_frame_begin();
        hw_page_draw();
        us_gpu_frame_end();
        us_gpu_drain();
        running = us_dlg_update(&res);
        hw_tick();
    }
    (void)sceIoRemove(path);
    hw_put("reg.dlg.card_full.err", running ? "timed out" : us_err_name(res.err));
    hw_put_x("reg.dlg.card_full.raw", (uint32_t)res.raw);
    hw_put("reg.dlg.card_full", "recorded: the utility's raw code on a full card (US_E_SAVE_FULL's)");
    hw_release(mark);
}

void hw_reg_sys(void) {
    card_full();
    hw_skip("reg.vfpu", "the engine holds no VFPU code (architecture.md: base/psp/vfpu.c and its C twin): nothing "
                        "to compare");
    hw_flush();
}
