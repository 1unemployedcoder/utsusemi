# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# lint-path: tools/fixture.py
# lint-what: the fact's provenance row; a pointer to format documentation; a former path of our own code;
# a relative path that lands on our own file

# the table layout: docs/design/provenance.md P-1 (learned from OpenBGI docs/format.md)
TABLE: list[int] = []

# the DCT part that OpenBGI's code informed lived in converter/src/old_package/_native.c before a move
FORMER: list[int] = []

# the bounds checks OpenBGI's decoder lacks are ours: ../converter/src/utsusemi/bgi/_native_dct.c
RELATIVE: list[int] = []
