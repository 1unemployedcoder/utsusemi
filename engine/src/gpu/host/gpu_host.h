// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The records and switches of gpu's host implementation (gpu/host/gpu_host.c), for host tests and the host
// build's driver only (ADR-0063, T-RENDER-REC): every GE call in order, a model of the display lists' lives
// (a list started in memory the GE may still read) and sizes (the bytes the PSP's list holds), a check of VRAM reads
// (content needed across frames, INV-GPU-8; a pass sampling its own target, INV-GPU-7), a model of the display's latch
// and of the GE drawing the frame buffer on screen, virtual vblanks, and firmware calls made to fail. Not part of
// gpu.h: nothing on the PSP has them, and no module includes this header.

#ifndef US_GPU_HOST_H
#define US_GPU_HOST_H

#include <stdint.h>

#include "gpu/gpu.h"

// What one recorded call did.
typedef enum us_gpu_host_kind_t {
    US_GPU_HOST_INIT = 0,         // the GE started: a = the frame buffer drawn first, b = the one shown
    US_GPU_HOST_INIT_END = 1,     // the init list ran, the display is on
    US_GPU_HOST_LIST_START = 2,   // ptr = the list's memory, a = its bytes, b = the frame buffer it draws
    US_GPU_HOST_LIST_FINISH = 3,  // a = the bytes the list holds
    US_GPU_HOST_KICK = 4,         // ptr = the list handed to the GE
    US_GPU_HOST_WAIT_IDLE = 5,    // every list handed over is complete
    US_GPU_HOST_DISPLAY = 6,      // a = the frame buffer shown from the next vblank
    US_GPU_HOST_VBLANK = 7,       // a vblank waited for; a = the counter after it
    US_GPU_HOST_SET = 8,          // a = the state (gpu_port.h us_gpu_port_cap_t), b = 1 on, 0 off
    US_GPU_HOST_TARGET = 9,       // surface = the new target
    US_GPU_HOST_CLEAR = 10,       // a = the colour
    US_GPU_HOST_FILL = 11,        // r = the pixels, a = the colour
    US_GPU_HOST_TEX = 12,         // ptr = the texels' address, tex = the descriptor
    US_GPU_HOST_TEX_SYNC = 13,    // TEXSYNC
    US_GPU_HOST_TEX_FLUSH = 14,   // TEXFLUSH
    US_GPU_HOST_SPRITE = 15,      // q = the sprite (pixels and texels in sixteenths), one event per sprite; a = its
                                  // index in its draw call (one vertex array), b = the call's sprites
    US_GPU_HOST_COPY = 16,        // surface = the source, r = its rectangle, dst = the destination at (a, b)
    US_GPU_HOST_DEBUG_TEXT = 17,  // a = the frame buffer the text is on
    US_GPU_HOST_ALIAS16 = 18,     // surface = the new target, viewed through the 16-bit alias
    US_GPU_HOST_LIST_MEMORY = 19, // ptr = the memory handed out, a = its bytes
    US_GPU_HOST_CLUT = 20,        // ptr = the entries, a = the format (gpu.h us_gpu_clut_format_t), b = the shift,
                                  // c = the entries' count
    US_GPU_HOST_BLEND = 21,       // blend = the equation (blending on is a SET of US_GPU_PORT_CAP_BLEND)
    US_GPU_HOST_LOGIC = 22,       // a = the operation (gpu.h us_gpu_logic_t)
    US_GPU_HOST_MODULATE = 23,    // a = the colour
    US_GPU_HOST_TEX_ADD = 24,     // a = the colour the texels are added to (TFX_ADD)
    US_GPU_HOST_SCISSOR = 25,     // r = the pixels of the target the draws that follow are restricted to
    US_GPU_HOST_FAN = 26,         // fan = a triangle fan's corners (a rotated quad cut to the target), c = their count
    US_GPU_HOST_NONE = 27,        // no call: never recorded (a test's stand-in for an event past the last)
} us_gpu_host_kind_t;

// One recorded call; the fields its kind names hold its arguments, the others are zero.
typedef struct us_gpu_host_event_t {
    const void *ptr;
    us_gpu_tex_t tex;
    us_gpu_host_kind_t kind;
    uint32_t a;
    uint32_t b;
    uint32_t c;
    us_gpu_surface_t surface;
    us_gpu_surface_t dst;
    us_gpu_blend_t blend;
    us_gpu_quad_t q;
    us_gpu_rect_t r;
    us_gpu_vertex_t fan[US_GPU_FAN_MAX];
} us_gpu_host_event_t;

// A firmware call the host can make fail.
typedef enum us_gpu_host_call_t {
    US_GPU_HOST_CALL_INIT = 0,       // the GE's start
    US_GPU_HOST_CALL_LIST_START = 1, // starting a list
    US_GPU_HOST_CALL_KICK = 2,       // handing a list to the GE
    US_GPU_HOST_CALL_WAIT_IDLE = 3,  // waiting for the GE
    US_GPU_HOST_CALL_DISPLAY = 4,    // setting the frame buffer shown
    US_GPU_HOST_CALL_VBLANK = 5,     // waiting for the vblank
    US_GPU_HOST_CALLS = 6,           // the number of calls above
} us_gpu_host_call_t;

// Puts the record, the switches and the models back to their boot state: no event, no list in flight, the
// counter at zero, the eDRAM the map needs, nothing failing, no VRAM kept across frames.
void us_gpu_host_reset(void);

// The events recorded since the last reset, oldest first; `*count` receives their number. Recording more
// than the host keeps is a failed US_ASSERT.
const us_gpu_host_event_t *us_gpu_host_events(uint32_t *count);

// Drops the events recorded so far, the models keeping their state: a long run (the slice's host run over the
// converter's real package, engine/tests/test_slice.c) forgets each frame's events once that frame has ended.
void us_gpu_host_forget(void);

// Makes `call` return the firmware code `code` (negative) from now on; 0 makes it succeed again.
void us_gpu_host_fail(us_gpu_host_call_t call, int32_t code);

// The next vblank wait advances the counter by 1 + `extra`: a frame that overran by `extra` vblanks.
void us_gpu_host_overrun(uint32_t extra);

// Makes the GE report `bytes` of eDRAM.
void us_gpu_host_set_edram(uint32_t bytes);

// Declares `bytes` of VRAM at `offset` as content a later frame may read (the transition snapshot, from the
// VRAM map; INV-GPU-8). Up to four ranges.
void us_gpu_host_keep(uint32_t offset, uint32_t bytes);

// The VRAM reads (texture rows a sprite sampled, rows a copy read) of content written neither earlier in the
// same list nor in a kept range, since the last reset: what a later frame needed from VRAM (INV-GPU-8).
uint32_t us_gpu_host_stale_reads(void);

// The lists started in memory the GE had been handed and had not been waited for (the lives of display
// lists, architecture.md section 7), since the last reset.
uint32_t us_gpu_host_list_overwrites(void);

// The sprites that sampled the rows of VRAM their own target covers (a pass reading the buffer it renders
// into, INV-GPU-7), since the last reset.
uint32_t us_gpu_host_self_reads(void);

// Makes the display take a frame buffer asked for (us_gpu_port_display) at the vblank after the next one (`late`), not
// at the next one (the reset state: the firmware's documented NEXTFRAME): a display that latches a vblank late, the
// hardware hazard the frame recorder looks for on the PSP (render.md section 11). us_gpu_port_display_now reports the
// frame buffer the model scans out.
void us_gpu_host_latch_late(bool late);

// The times since the last reset that the GE was handed a list drawing the frame buffer the display scans out, or that
// a vblank found the display scanning out a frame buffer a list still in flight draws: the GE drawing the frame on
// screen, which the frame pipeline's order rules out while the display latches at the vblank asked for.
uint32_t us_gpu_host_scan_hazards(void);

// The host's VRAM (the CPU's view of it, us_gpu_vram_view): the tests write and read it; nothing draws it.
uint8_t *us_gpu_host_vram(void);

// The bytes the list being built holds so far on the PSP, at most: the sum of the US_BUDGET_GPU_PORT_BYTES_* of
// its calls, which the PSP port asserts are upper bounds (the display list's room, ruling LR-24). A call that would
// leave no room for the list's finish is a failed US_ASSERT, as on the PSP.
uint32_t us_gpu_host_list_bytes(void);

#endif // US_GPU_HOST_H
