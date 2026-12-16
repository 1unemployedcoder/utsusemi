# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""What a command hands back to the command line (docs/design/agents.md section 4): whether its checks
passed, the result document its `--json` output carries, and the lines it prints without `--json`."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

from .. import common


@dataclass(frozen=True)
class Report:
    """A command's outcome: `ok` (exit 0, else 1: a check failed), `result` (the `result` member of its
    JSON document, schema `spec/schemas/cli/<command>.json`), `lines` (its prose summary)."""

    ok: bool
    result: dict[str, Any]
    lines: tuple[str, ...]


Command = Callable[[argparse.Namespace], Report]


class UsageError(Exception):
    """The command line itself is wrong (argparse's error): exit 2."""


class Parser(argparse.ArgumentParser):
    """argparse with its errors raised (so that `--json` can report them as one document) instead of
    printed with an exit."""

    def error(self, message: str) -> NoReturn:
        raise UsageError(f"{self.prog}: {message}")


if TYPE_CHECKING:
    Sub = argparse._SubParsersAction[Parser]  # what each command module adds its parsers to


def add_json(p: argparse.ArgumentParser) -> None:
    """The `--json` option every command takes (P-OUT-1)."""
    p.add_argument("--json", action="store_true", help="print one JSON document (spec/schemas/cli/) instead of prose")


def path_text(p: Path) -> str:
    """A path as the JSON documents carry it."""
    return str(p)


def traces(trace: Sequence[str] | None, folders: Sequence[str] | None) -> list[Path]:
    """--trace files and every trace.jsonl under --traces folders (sorted), once each; a named file or
    folder that does not exist is a missing input (exit 3)."""
    paths = [common.existing(t, "trace") for t in trace or []]
    for d in folders or []:
        paths += sorted(p.resolve() for p in common.existing(d, "traces folder", folder=True).rglob("trace.jsonl"))
    seen: set[Path] = set()
    out = []
    for p in paths:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out
