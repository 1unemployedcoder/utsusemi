// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The whole game's EBOOT with the GE switched (main.c, ge_off.h): the firmware's display-list calls, which the link
// routes here (Makefile: --wrap), reach the firmware while the switch is on (the boot's lists, and the slice driver's
// windows before its dumps: engine/tests/us_test_slice.h) and take no list while it is off. sceGu builds every list as
// the product does and gpu hands each over and waits for it as the product does; off, the GE is given none, so a list
// is done at once and nothing is drawn, and each call answers as the firmware does for a list it has finished: an
// enqueue a list id, the others zero (pspge.h). Only SNAP holds GE output across frames (spec/vram.toml), so the frames
// drawn after the GE comes on are whole, but for a transition's snapshot taken while it was off (the driver says so).

#include "ge_off.h"

#include <pspge.h>

int __wrap_sceGeListEnQueue(const void *list, void *stall, int cbid, PspGeListArgs *arg);
int __wrap_sceGeListEnQueueHead(const void *list, void *stall, int cbid, PspGeListArgs *arg);
int __wrap_sceGeListUpdateStallAddr(int qid, void *stall);
int __wrap_sceGeListSync(int qid, int syncType);
int __wrap_sceGeDrawSync(int syncType);
int __real_sceGeListEnQueue(const void *list, void *stall, int cbid, PspGeListArgs *arg);
int __real_sceGeListEnQueueHead(const void *list, void *stall, int cbid, PspGeListArgs *arg);
int __real_sceGeListUpdateStallAddr(int qid, void *stall);
int __real_sceGeListSync(int qid, int syncType);
int __real_sceGeDrawSync(int syncType);

// The list id every enqueue answers while off (a firmware id is positive).
#define GE_OFF_LIST 1

static bool s_on = true; // the boot's lists reach the GE

void ge_off_switch(bool on) {
    if (s_on && !on) {
        (void)__real_sceGeDrawSync(0); // the lists the GE holds are done before it is given none
    }
    s_on = on;
}

int __wrap_sceGeListEnQueue(const void *list, void *stall, int cbid, PspGeListArgs *arg) {
    return s_on ? __real_sceGeListEnQueue(list, stall, cbid, arg) : GE_OFF_LIST;
}

int __wrap_sceGeListEnQueueHead(const void *list, void *stall, int cbid, PspGeListArgs *arg) {
    return s_on ? __real_sceGeListEnQueueHead(list, stall, cbid, arg) : GE_OFF_LIST;
}

int __wrap_sceGeListUpdateStallAddr(int qid, void *stall) {
    return s_on ? __real_sceGeListUpdateStallAddr(qid, stall) : 0;
}

int __wrap_sceGeListSync(int qid, int syncType) {
    return s_on ? __real_sceGeListSync(qid, syncType) : 0;
}

int __wrap_sceGeDrawSync(int syncType) {
    return s_on ? __real_sceGeDrawSync(syncType) : 0;
}
