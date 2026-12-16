// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The switches and records of io's host implementation (io/host/io_host.c), for host tests and the host
// build's driver only: the Memory Stick's presence, reads and opens made to fail, and what io asked the
// platform for. Files are the Mac's own, by the paths io is given; as on the PSP, at most
// runtime.io.params.firmware_open_files descriptors are open at once (an open or an append past them fails with
// the firmware's code). Not part of io.h: nothing on the PSP has them, and no module includes this header.

#ifndef US_IO_HOST_H
#define US_IO_HOST_H

#include <stdbool.h>
#include <stdint.h>

// What io asked the platform for since the last us_io_host_reset.
typedef struct us_io_host_calls_t {
    uint32_t opens;    // opens that reached the platform, failed ones included
    uint32_t closes;   // closes
    uint32_t reads;    // reads, failed ones included
    uint32_t queries;  // presence queries
    uint32_t appends;  // appends
    uint32_t open_max; // the most descriptors open at once (the reads' and an append's), from those open at the reset
    uint32_t refused;  // opens and appends refused at the firmware's limit (runtime.io.params.firmware_open_files)
} us_io_host_calls_t;

// Puts every switch and record back: the medium present, nothing fails (the descriptors still open stay open,
// and counted).
void us_io_host_reset(void);

// Takes the medium out (false) or puts it back (true): while it is out, opens and reads fail as on the PSP.
void us_io_host_medium(bool present);

// Makes the presence query fail with `code` (negative) from now on; 0 makes it answer again.
void us_io_host_medium_fail(int32_t code);

// Makes the next `count` reads fail: with `code` when negative, as a short read (half the bytes) when 0.
void us_io_host_fail_reads(uint32_t count, int32_t code);

// Makes opens fail with `code` (negative) from now on; 0 makes them succeed again.
void us_io_host_fail_opens(int32_t code);

// The record of calls.
us_io_host_calls_t us_io_host_calls(void);

#endif // US_IO_HOST_H
