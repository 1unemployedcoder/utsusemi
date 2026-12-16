# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The repository and the data rule's output guard (docs/design/style.md P-REPO-1, AGENTS.md "The data
rule"): no command writes game data, or anything derived from it, inside the repository. The one
exception, `align` writing the content-free profile tables, validates every table first
(`utsusemi.bgi.profile.write`) and does not pass through this guard."""

from __future__ import annotations

from pathlib import Path

from .errors import ConverterError, MissingInputError

# converter/src/utsusemi/common/repo.py -> the repository root
REPO_ROOT = Path(__file__).resolve().parents[4]


class DataRuleError(ConverterError):
    """An output directory inside the repository (a usage error: exit 2)."""


def outside_repo(path: str | Path) -> Path:
    """`path` resolved, refused when it is the repository or lies inside it."""
    p = Path(path).expanduser().resolve()
    root = REPO_ROOT.resolve()
    if p == root or root in p.parents:
        raise DataRuleError(f"refusing to write game-derived data inside the repository: {p}")
    return p


def existing(path: str | Path, what: str, *, folder: bool = False) -> Path:
    """`path` resolved; MissingInputError (exit 3) naming `what` when it is not an existing file (or
    folder)."""
    p = Path(path).expanduser().resolve()
    if not (p.is_dir() if folder else p.is_file()):
        raise MissingInputError(f"{what} not found: {p}")
    return p
