// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Save and sleep building blocks of systest.c, shared by subahibi_sys and subahibi_check2.
#ifndef BENCH_SYSTEST_H
#define BENCH_SYSTEST_H

// ICON0 (a 144x80 PNG screenshot of the status screen made on the PSP) and the save
// parameters recorded under sys.save.*. 0 on success.
int save_setup(void);
// AUTOSAVE "AUTO" -> files check (ICON0 bytes, PARAM.SFO TITLE) -> AUTOLOAD, no dialog.
// Verdicts sys.save.auto_roundtrip and sys.save.files_ok; returns the round-trip verdict.
int save_auto_test(void);
// SAVE dialog for "DIALOG" (any old copy removed first, so it is always "new data").
// Returns the dialog result (0 saved, 1 cancelled, < 0 firmware error, or a timeout code).
int save_dialog_save(int timeout_s);
// LOAD dialog for "DIALOG", byte comparison; verdict sys.save.dialog_roundtrip.
int save_dialog_load(int timeout_s, int save_result);
// 1 if the system's confirm button is CROSS (western), 0 if CIRCLE (Japanese).
int save_confirm_is_cross(void);
// Sleep/resume while streaming and playing; see systest.c.
void sleep_test(int timeout_s, int page);

#endif
