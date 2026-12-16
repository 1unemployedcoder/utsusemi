// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: an owner annotation as a block comment (only // owner: <thread>)

struct state {
    int frame; /* owner: main */
};
