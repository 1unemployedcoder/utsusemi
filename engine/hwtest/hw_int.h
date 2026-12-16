// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The frame's boot steps, called by main.c only: the result file, the seeds, the pages, the GE images.

#ifndef HW_INT_H
#define HW_INT_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"

// Names the run's result file (results/check3_<date>_<time>.txt beside the EBOOT; the folder is made).
void hw_frame_open(void);
// Reads seed.txt beside the EBOOT, if there is one.
void hw_seeds_load(void);
// Takes the page texture from the work arena and starts the controller; in smoke mode reads pad.txt beside the EBOOT
// if there is one (hw_wait_button).
void hw_page_init(void);
// The scripted presses' counts (c3.pad.*, when pad.txt was read) and c3.stale_page_reads, at the run's end.
void hw_page_report(void);
// The samples listened to and the pictures looked at, and those that failed (c3.sense.*: sense.c), at the run's end.
void hw_sense_report(void);
// Reads item 6's marker in results/ (item6.c): a run that powered off during its sleep with volatile memory locked
// (c3.item6.a1.cold_boot), whose answer item 6 then records instead of asking that sleep again. Boot, after the seeds.
void hw_item6_boot(void);
// Opens the converted package (pkg.c; pack starts io whether or not a package is there). Boot, after gpu and diag.
void hw_pkg_boot(void);
// Sets the run's folders (its own, and the card's data: the same but in a link run) and mode (main.c).
void hw_run_init(const char *dir, const char *data, bool smoke);
// Notes the user partition's largest free block before boot takes anything (unload.c: c3.link.mem_back). Boot, first.
void hw_link_boot(void);
// The end of a link run (unload.c): everything the program holds given back and its module unloaded, PSPLink's shell
// carrying on (the emulator: the run ended); parked instead when a thread of it could still run. Never returns.
US_NORETURN void hw_link_end(void);
// The items' numbers run from 1; branch names are kept for the final page.
#define HW_ITEMS 14u
// The verdicts written so far: passed and failed.
void hw_verdict_counts(uint32_t *passed, uint32_t *failed);
// The branch item `item` selected in this run ("" when it did not run).
const char *hw_branch_of(uint32_t item);

#endif // HW_INT_H
