# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The side files a synthetic trace needs beside it (`utsusemi.bgi.sides.require`, ruling W3-R43 m2): every standard
trace has its `background.jsonl`, and its `returns.jsonl` where a sprite command took time, each under the digest of
the commands of the run it comes from."""

from __future__ import annotations

import json
from pathlib import Path

from utsusemi.bgi import sides


def write(folder: Path, background: list[str] | None = None, returns: list[str] | None = None) -> None:
    """Write the side files beside `folder`/trace.jsonl: `background.jsonl` with the `background` lines and, where the
    trace has a sprite command that took time, `returns.jsonl` with the `returns` lines, each under its digest."""
    lines = sides.commands(folder / "trace.jsonl")
    head = {"ev": "background", "digest": sides.command_digest(lines)}
    (folder / sides.BACKGROUND).write_text("".join(x + "\n" for x in [json.dumps(head), *(background or [])]))
    span = sides.window(lines)
    if span is not None:
        n = next((k for k, e in enumerate(lines) if int(str(e["t0"])) > span[1]), len(lines))
        top = {"ev": "returns", "digest": sides.command_digest(lines[:n]), "commands": n}
        (folder / sides.RETURNS).write_text("".join(x + "\n" for x in [json.dumps(top), *(returns or [])]))
