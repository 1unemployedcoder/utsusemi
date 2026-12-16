// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: PSPSDK pspge.h (BSD): sceGeEdramSetSize takes 0x200000 or 0x400000 and refuses the larger on the first
// PSP model; sceGeEdramGetSize reads the size back. The list's calls follow pspgu.h and the PSPSDK gu samples (BSD).
// Check 3 item 9 (check3.md, ADR-0084): whether the PSP-3000 under ARK-4 gives the GE 4 MiB of eDRAM. The size is
// set and read back; with 4 MiB, a list of its own (outside gpu, whose map and checks stop at the 2 MiB the design
// keeps) renders a RAM pattern into VRAM above 2 MiB and samples it back from there into a second place above
// 2 MiB; both must hold the pattern. The size goes back to 2 MiB afterwards. Recorded only: no branch changes.

#include <stdio.h>
#include <string.h>

#include <pspge.h>
#include <pspgu.h>

#include "base/base.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "sys/sys.h"

#define TW       256u // the pattern: 256 x 128 texels, 8888
#define TH       128u
#define PITCH    512u                             // the targets' stride in pixels
#define UPPER_A  (US_VRAM_TOTAL_BYTES + 0x10000u) // a target above 2 MiB, and the second one below it
#define UPPER_B  (UPPER_A + PITCH * TH * 4u)
#define UNCACHED 0x40000000u

typedef struct vertex_t {
    uint16_t u;
    uint16_t v;
    int16_t x;
    int16_t y;
    int16_t z;
} vertex_t;

static void sprite(void) {
    vertex_t *v = sceGuGetMemory(2u * sizeof(vertex_t));
    v[0] = (vertex_t){0, 0, 0, 0, 0};
    v[1] = (vertex_t){TW, TH, (int16_t)TW, (int16_t)TH, 0};
    sceGuDrawArray(GU_SPRITES, GU_TEXTURE_16BIT | GU_VERTEX_16BIT | GU_TRANSFORM_2D, 2, 0, v);
}

// The CRC of the TW x TH pixels at `offset` (stride PITCH), or of the pattern (stride TW) when `ram` is given.
static uint32_t crc_rect(const uint32_t *ram, uint32_t offset) {
    const uint32_t *base = ram != NULL ? ram : (const uint32_t *)(((uintptr_t)sceGeEdramGetAddr() | UNCACHED) + offset);
    const uint32_t stride = ram != NULL ? TW : PITCH;
    uint32_t crc = 0;
    for (uint32_t y = 0; y < TH; y++) {
        crc = us_base_crc32(crc, base + (size_t)y * stride, TW * 4u);
    }
    return crc;
}

// Renders the pattern to UPPER_A, then UPPER_A to UPPER_B; true when both hold it.
static bool render_upper(void) {
    const us_dma_buf_t tex = hw_take(TW * TH * 4u);
    const us_dma_buf_t list = hw_take(16384u);
    uint32_t seed = 0xED4A0000u;
    uint32_t *px = tex.ptr;
    for (uint32_t i = 0; i < TW * TH; i++) {
        px[i] = hw_rand(&seed);
    }
    us_sys_dma_to_device(&tex, 0, tex.bytes);
    us_sys_dma_to_device(&list, 0, list.bytes);
    us_sys_dma_from_device(&list, 0, list.bytes);
    hw_stage("item9 render above 2 MiB");
    sceGuStart(GU_DIRECT, list.ptr);
    sceGuDisable(GU_BLEND);
    sceGuDisable(GU_DEPTH_TEST);
    sceGuEnable(GU_SCISSOR_TEST);
    sceGuScissor(0, 0, (int)TW, (int)TH);
    sceGuTexMode(GU_PSM_8888, 0, 0, 0);
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
    sceGuTexFilter(GU_NEAREST, GU_NEAREST);
    sceGuEnable(GU_TEXTURE_2D);
    sceGuDrawBufferList(GU_PSM_8888, (void *)(uintptr_t)UPPER_A, (int)PITCH);
    sceGuTexImage(0, (int)TW, (int)TH, (int)TW, tex.ptr);
    sceGuTexFlush();
    sprite();
    sceGuDrawBufferList(GU_PSM_8888, (void *)(uintptr_t)UPPER_B, (int)PITCH);
    sceGuTexImage(0, (int)TW, (int)TH, (int)PITCH, (uint8_t *)sceGeEdramGetAddr() + UPPER_A);
    sceGuTexFlush();
    sprite();
    sceGuFinish();
    const int rc = sceGuSync(GU_SYNC_FINISH, GU_SYNC_WHAT_DONE);
    hw_put_i("c3.item9.list_rc", rc);
    const uint32_t want = crc_rect(px, 0);
    const uint32_t a = crc_rect(NULL, UPPER_A);
    const uint32_t b = crc_rect(NULL, UPPER_B);
    hw_put_x("c3.item9.crc.pattern", want);
    hw_put_x("c3.item9.crc.rendered", a);
    hw_put_x("c3.item9.crc.sampled", b);
    return rc >= 0 && a == want && b == want;
}

void hw_item9(void) {
    us_gpu_drain();
    hw_put_u("c3.item9.size_before", sceGeEdramGetSize());
    hw_stage("item9 sceGeEdramSetSize 4 MiB");
    const int set = sceGeEdramSetSize((int)US_VRAM_EDRAM_MAX_BYTES);
    hw_put_x("c3.item9.set_rc", (uint32_t)set);
    const uint32_t real = sceGeEdramGetSize();
    const uint32_t size = hw_measure("c3.item9.size_after", real);
    bool upper = false;
    if (real == US_VRAM_EDRAM_MAX_BYTES) {
        upper = render_upper();
    } else {
        hw_skip("c3.item9.render", "the size did not read back 4 MiB");
    }
    const uint32_t ok = hw_measure("c3.item9.upper_ok", upper ? 1u : 0u);
    hw_stage("item9 sceGeEdramSetSize 2 MiB");
    hw_put_x("c3.item9.restore_rc", (uint32_t)sceGeEdramSetSize((int)US_VRAM_TOTAL_BYTES));
    hw_put_u("c3.item9.size_restored", sceGeEdramGetSize());
    const bool pass = size == US_VRAM_EDRAM_MAX_BYTES && ok == 1u;
    char why[80] = "the upper half did not hold the pattern";
    if (size != US_VRAM_EDRAM_MAX_BYTES) {
        (void)snprintf(why, sizeof why, "the size reads back %lu bytes", (unsigned long)size);
    }
    hw_verdict("c3.item9.edram_4mib", pass, why);
    hw_branch(9, "recorded",
              pass ? "4 MiB works: a known reserve; the design keeps the 2 MiB map"
                   : "4 MiB not available: the design keeps the 2 MiB map (nothing changes)");
}
