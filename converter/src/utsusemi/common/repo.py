# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The repository and the data rule's output guard (docs/design/style.md P-REPO-1, AGENTS.md "The data
rule"): no command writes game data, or anything derived from it, inside the repository. The one
exception, `align` writing the content-free profile tables, validates every table first
(`utsusemi.bgi.profile.write`) and does not pass through this guard.

The converter reads files of the repository while it runs (the specs, tools/versions.toml, its lock, setup.py: the
manifest's and the cache's digests) and the fonts. `layout` says where they lie: in a checkout, where the package is
`<root>/converter/src/utsusemi`, below that root; anywhere else the package is installed, as the player's bundle
carries it (tools/bundle.py), and they lie in `<prefix>/share/utsusemi/` under the same repository paths, the fonts in
its `fonts/`. The guard keeps every output out of the checkout, or out of an installed converter's own prefix."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from .errors import ConverterError, MissingInputError

PACKAGE = "converter/src/utsusemi"  # the package's folder in the repository
PACKAGE_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Layout:
    """Where the files beside the package lie (see the module text)."""

    root: Path  # the repository's files by their repository paths
    guarded: Path  # no output goes inside
    fonts: Path  # the pinned fonts


def layout(package: Path, prefix: Path) -> Layout:
    """The layout of the package in the folder `package`, run by an interpreter whose prefix is `prefix`."""
    root = package.parents[2]
    if package == root / PACKAGE and (root / "converter" / "uv.lock").is_file():
        return Layout(root, root, root / ".tools" / "fonts")
    share = prefix / "share" / "utsusemi"
    return Layout(share, prefix, share / "fonts")


_HERE = layout(PACKAGE_DIR, Path(sys.prefix).resolve())
REPO_ROOT = _HERE.root
FONTS_DIR = _HERE.fonts


def repo_file(path: str) -> Path:
    """Where the repository's file or folder `path` lies: the package where it is imported from, all else below
    REPO_ROOT."""
    return PACKAGE_DIR if path == PACKAGE else REPO_ROOT / path


class DataRuleError(ConverterError):
    """An output directory inside the repository, or an installed converter's own folder (a usage error: exit 2)."""


def outside_repo(path: str | Path) -> Path:
    """`path` resolved, refused when it is the repository (or an installed converter's own folder) or lies inside."""
    p = Path(path).expanduser().resolve()
    root = _HERE.guarded.resolve()
    if p == root or root in p.parents:
        where = "the repository" if _HERE.guarded == REPO_ROOT else "the converter's own folder"
        raise DataRuleError(f"refusing to write game-derived data inside {where}: {p}")
    return p


def existing(path: str | Path, what: str, *, folder: bool = False) -> Path:
    """`path` resolved; MissingInputError (exit 3) naming `what` when it is not an existing file (or
    folder)."""
    p = Path(path).expanduser().resolve()
    if not (p.is_dir() if folder else p.is_file()):
        raise MissingInputError(f"{what} not found: {p}")
    return p
