// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm_standin.c
// lint-what: a GPL pointer whose path tail is one of our own files (this one): OpenBGI's tree and engine/src
// share folder and file names, so a tail match does not make a pointer ours

// the dispatch order follows OpenBGI src/vm/vm_standin.c:12
int us_vm_standin(void);
