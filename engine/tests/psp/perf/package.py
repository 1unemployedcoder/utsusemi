# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (T-HOSTRUN's scenes).
"""The perf smoke's package (engine/tests/psp/perf/Makefile `smoke`, ruling LR-142): a short scenario of its own that
the product plays (its New game the header's entry), T-HOSTRUN's `seen` scene: the window shown, a page and its
message, a wait, its END, which brings the title back within a few seconds. So the frame-counter build's debug channel
runs the product's path from the title into a session and back to the title (smoke.sh's pad script and its QUIT are
fitted to it), not the synthetic package's every-op unit, which is the test mode's (T-SMOKE).

usage: package.py <output folder outside the repository>"""

from __future__ import annotations

import sys
from pathlib import Path

from utsusemi.cli import hostrun as hr
from utsusemi.cli import synthpkg
from utsusemi.common.repo import outside_repo
from utsusemi.gen import params
from utsusemi.psp import pack as pk
from utsusemi.psp import target as tg
from utsusemi.psp import textlist
from utsusemi.psp.package import text

SCENE = "seen"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    out = outside_repo(Path(argv[0]))
    out.mkdir(parents=True, exist_ok=True)
    scene = hr.SCENES[SCENE]()
    units = tuple(pk.UnitIn(u, pages, synthpkg.seen_of(u)) for u, pages in scene.units)
    entry = scene.units[0][0].name  # the scene's root: the new-game root
    script = pk.Script(
        units, hr.curves(), ("character:a",), hr.AUTO, hr.SPEEDS, 2, params.BUDGET_POOL_BLOCKS, entry=entry
    )
    fonts = tg.verified_fonts()
    f, texts, _ = text(fonts, tg.PspTarget(fonts), units, script.characters, textlist.fading(script.speeds))
    package = pk.build(script, f, list(scene.assets), texts=texts)
    for name, data in package.stamped(bytes(range(16))).items():
        (out / name).write_bytes(data)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
