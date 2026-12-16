# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (the scenario units of utsusemi.cli.hostrun, numbers).
"""Synthetic sessions for the whole game's checks (tools/tests/test_wholegame.py, `tools/wholegame.py smoke`): a
scenario of `utsusemi.cli.hostrun` written as a package the runtime boots (its save points added as the converter adds
them, so its resumable ops take captures), and a run folder in `wholegame.py sessions`' form holding one session of
it (its steps by `ir.timeline`, its plan, its row)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from utsusemi.cli import hostrun as hr
from utsusemi.cli import synthpkg
from utsusemi.gen import formats as gf
from utsusemi.ir import model as ir
from utsusemi.ir import saves
from utsusemi.ir.timeline import Timeline
from utsusemi.psp import pack as pk
from utsusemi.psp import target as tg
from utsusemi.psp.package import font

from . import whole


def package(scene: hr.Scene, folder: Path, pool: int = 1000) -> int:
    """The scenario's package written into `folder` (`pool`: its header's pool floor in blocks; the product's app boots
    only one its budget holds); its root unit's index (as converter/tests/test_play_hostrun.py)."""
    by_name = {u.name: u for u, _ in scene.units}
    added = saves.additions(by_name, saves.analyse(by_name, [scene.units[0][0].name]))
    units = tuple(pk.UnitIn(u, pages, synthpkg.seen_of(u), added[u.name]) for u, pages in scene.units)
    root = scene.units[0][0].name
    script = pk.Script(units, hr.curves(), ("character:a",), hr.AUTO, hr.SPEEDS, hr.SKIP_FRAMES, pool, entry=root)
    pages = tuple(p for _, ps in scene.units for p in ps)
    built = pk.build(script, font(tg.verified_fonts(), pages or synthpkg._pages()), scene.assets)
    for name, data in built.stamped(bytes(range(16))).items():
        (folder / name).write_bytes(data)
    block_id = ir.unit_block(scene.units[0][0].name)
    block = next(i for i, ident in built.identities.items() if ident == block_id)
    return (block & ((1 << gf.KEY_ASSET_INDEX_BITS) - 1)) - 1


def clock(scene: hr.Scene) -> Timeline:
    """The scenario's timeline at its pacing (its units, menus and seen reads)."""
    units = {u.name: u for u, _ in scene.units}
    return Timeline(units, hr.pacing(scene), scene.menus, seen=hr.seen_reads(scene))


def run_folder(scene: hr.Scene, root: int, session: whole.Session, out: Path, log: Callable[[str], None]) -> None:
    """`out` as `wholegame.py sessions` leaves it, holding `session` of the scenario (rooted at its first unit, whose
    index in the package is `root`): its steps, its plan and its row (RUN/sessions.jsonl)."""
    rows: list[dict[str, Any]] = whole.expected([session], clock(scene), {session.root: root}, out, log)
    with (out / "sessions.jsonl").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
