// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The whole game's EBOOT's GE switch (ge_off.c): the firmware's display-list calls reach the GE while it is on (the
// boot's, and the slice driver's windows before its dumps) and take no list while it is off.

#ifndef GE_OFF_H
#define GE_OFF_H

#include <stdbool.h>

// Turns the GE on or off for the lists handed over from now on; turning it off first waits for the lists it holds.
void ge_off_switch(bool on);

#endif // GE_OFF_H
