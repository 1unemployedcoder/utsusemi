# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# lint-path: tools/fixture_det.py
# lint-what: a directory listed in file-system order

from pathlib import Path


def names(d: Path) -> list[str]:
    return [p.name for p in d.iterdir()]
