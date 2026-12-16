# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/psp.sh's PSPLink side (docs/design/agents.md section 7): the shell protocol the Mac drives the PSP with over
USB, the USB host file system's server, the PSP program staged for a run, PSPLink's resident modules, an exception
mapped to our symbols and the link's guard (`link`); the card's files, the screen and PSPLink's lists over the link
(`ops`); a deploy over the link (`put`) through our copier on the PSP (`linkcp`, tools/linkcp)."""
