// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// dlg's private seam between the logic both platforms share (dlg.c) and the platform itself: implemented by
// dlg/psp/dlg_psp.c on the firmware and by dlg/host/dlg_host.c on macOS. Results are the firmware's raw
// codes (negative: an error); dlg.c turns them into us_err_t. Not a public header: only dlg includes it.

#ifndef US_DLG_PORT_H
#define US_DLG_PORT_H

#include "dlg/dlg.h"

// The utility's status as the firmware numbers it (PSPSDK psputility.h): none running, starting, shown (it
// wants its update each frame), done (it wants its shutdown), shut down (it goes back to none).
#define US_DLG_PORT_NONE     0
#define US_DLG_PORT_INIT     1
#define US_DLG_PORT_VISIBLE  2
#define US_DLG_PORT_QUIT     3
#define US_DLG_PORT_FINISHED 4

// The priorities of the utility's own threads (PSPSDK psputility.h pspUtilityDialogCommon: its graphics, access or
// file IO, font and sound threads; lower is higher), which dlg.c chooses by whose time the request runs in.
typedef struct us_dlg_port_priorities_t {
    int32_t graphics;
    int32_t access;
    int32_t font;
    int32_t sound;
} us_dlg_port_priorities_t;

// Starts the utility on `req`, its threads at `priorities`, with the system's language and confirm button; its result
// code.
US_THREADS(main)
int32_t us_dlg_port_start(const us_dlg_save_t *req, const us_dlg_port_priorities_t *priorities, int32_t language,
                          bool cross_confirms);

// The utility's status (above), or a negative code.
US_THREADS(main)
int32_t us_dlg_port_status(void);

// Lets the shown utility run and draw one frame.
US_THREADS(main)
void us_dlg_port_update(void);

// Asks the done utility to shut down; its result code.
US_THREADS(main)
int32_t us_dlg_port_shutdown(void);

// What the utility reported: its result (0 success), the record's bytes, an automatic load's ICON0 bytes (when it was
// asked to read it) and the save name it used.
US_THREADS(main)
void us_dlg_port_outcome(int32_t *result, uint32_t *bytes, uint32_t *icon_bytes, char name[US_DLG_NAME_BYTES]);

#endif // US_DLG_PORT_H
