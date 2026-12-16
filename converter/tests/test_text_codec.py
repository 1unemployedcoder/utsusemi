# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (the synthetic package of utsusemi.cli.synthpkg, the pinned OFL faces).
"""T-CODEC, the text module's side (docs/design/testing.md): the font pack and the unit block the converter writes
are the ones the runtime's `text` reads, with the converter's meaning. The synthetic package's font pack (the glyph
table and the T4 atlas pages of `psp.atlas`) and its unit block with two pages (an ADV page with a name plate, an NVL
page in the Japanese face with a ruby glyph) are read by the C module (engine/tests/test_text.c `codec`, built by
tools/engine-check.mk with the host flags and sanitizers), which types each page as `play` polls it and lists the
frame's sprites. The typing's end must be the converter's typing primitive's (`ir.textpoll`, script.md section 6)
for the same nodes, and every sprite the glyph record's pen plus the atlas entry's offset, size and texels, shadows
first."""

from __future__ import annotations

import os
import struct
import subprocess
from pathlib import Path

import pytest

from utsusemi.cli import synthpkg
from utsusemi.common import runner
from utsusemi.gen import formats as gf
from utsusemi.gen import params
from utsusemi.ir import clock, textpoll
from utsusemi.psp import atlas, uitext
from utsusemi.psp import bytecode as bc
from utsusemi.psp import target as tg

ROOT = Path(__file__).resolve().parents[2]
SPEED = 0  # the synthetic speed table's first record
OPAQUE = 255
WINDOW = {
    "adv": (params.RUNTIME_TEXT_PARAMS_WINDOW_ADV_TEXT_X, params.RUNTIME_TEXT_PARAMS_WINDOW_ADV_TEXT_Y),
    "nvl": (params.RUNTIME_TEXT_PARAMS_WINDOW_NVL_TEXT_X, params.RUNTIME_TEXT_PARAMS_WINDOW_NVL_TEXT_Y),
}
PLATE = (params.RUNTIME_TEXT_PARAMS_WINDOW_NAMEPLATE_TEXT_X, params.RUNTIME_TEXT_PARAMS_WINDOW_NAMEPLATE_TEXT_Y)


@pytest.fixture(scope="module")
def test_text(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("engine-check")
    cmd = [
        str(runner.resolve("gmake")),
        "-s",
        f"-j{os.cpu_count() or 1}",  # the engine's sources side by side
        "-f",
        str(ROOT / "tools" / "engine-check.mk"),
        f"OUT={out}",
        f"{out}/host/test_text",
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out / "host" / "test_text"


def _assets(files: dict[str, bytes], cls: str) -> list[bytes]:
    """The assets of a class's (one-part) pack, in id order."""
    data = files[f"{cls}00.usp"]
    h = gf.PackHeader.unpack(data)
    out: list[bytes] = []
    for i in range(h.asset_count):
        e = gf.PackIndexEntry.unpack(data, h.index_offset + i * gf.PackIndexEntry.FORMAT.size)
        at = h.data_offset + e.sector * gf.META_SECTOR
        out.append(data[at : at + e.size])
    return out


def _expected(page: bc.Page, a: atlas.Atlas) -> list[tuple[int, ...]]:
    """The sprites of a fully typed page: the shadows, then the glyphs; each pass the name plate's records (ADV) then
    the page's; a record with an empty bitmap makes none."""
    runs = [(page.speaker if page.style == "adv" else (), PLATE), (page.glyphs, WINDOW[page.style])]
    out: list[tuple[int, ...]] = []
    for shadow in (True, False):
        for glyphs, (x0, y0) in runs:
            for gl in glyphs:
                e = a.entries[a.glyph_id(gl.face, gl.size, gl.cp)]
                r = e.shadow if shadow else e.glyph
                if r.w and r.h:
                    x, y = x0 + gl.x + r.dx, y0 + gl.y + r.dy
                    clut = 0 if shadow else 1  # the shadow's palette; colour 0's
                    out.append((r.page, clut, OPAQUE, x, y, x + r.w, y + r.h, r.x, r.y, r.x + r.w, r.y + r.h))
    return out


def _nodes(page: bc.Page) -> int:
    """The typing nodes of a page (formats.toml [text.glyph]): every glyph but a ruby one, and the spaces it counts."""
    return sum((gl.flags >> gf.TEXT_GLYPH_SPACES_SHIFT) + (0 if gl.flags & 1 else 1) for gl in page.glyphs)


def test_synthetic_pages(test_text: Path, tmp_path: Path) -> None:
    fonts = tg.verified_fonts()
    package = synthpkg.build(fonts)
    script = synthpkg.script()
    pages = script.units[0].pages
    every = [*pages, *uitext.pages(tg.PspTarget(fonts), script.characters)]  # the font holds the interface texts' too
    a = atlas.build(atlas.used((gl.face, gl.size, gl.cp) for p in every for gl in (*p.glyphs, *p.speaker)), fonts)
    font = _assets(dict(package.files), "font")
    blocks = [b for b in _assets(dict(package.files), "script")[1:] if gf.UnitBlock.unpack(b).pages]
    assert len(blocks) == 1 and font[0] == a.table()
    glyph_us, fade_us, _ = script.speeds[SPEED]
    data = struct.pack("<I", len(font)) + b"".join(struct.pack("<I", len(x)) + x for x in font)
    data += struct.pack("<I", len(blocks[0])) + blocks[0] + struct.pack("<II", glyph_us, fade_us)
    path = tmp_path / "text.bin"
    path.write_bytes(data)
    r = subprocess.run([str(test_text), "codec", str(path)], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = [line.split() for line in r.stdout.splitlines()]
    cadence = textpoll.Cadence(clock.PSP, params.RUNTIME_PLAY_PARAMS_IDLE_SLEEP_MS * 1000)
    for k, page in enumerate(pages):
        if page.style == "choice":  # a choice's option page: ui draws it, the codec types none
            continue
        # its first poll at the next vblank, as after a step that presented
        want = textpoll.typing_end(0, True, clock.Glyphs(_nodes(page)), glyph_us // 1000, fade_us // 1000, cadence)
        assert [int(x[2]) for x in lines if x[0] == "end" and int(x[1]) == k] == [want]
        got = [tuple(int(v) for v in x[2:]) for x in lines if x[0] == "sprite" and int(x[1]) == k]
        assert got == _expected(page, a)
    assert any(gl.flags & 1 for gl in pages[1].glyphs) and pages[0].speaker  # the ruby glyph and the plate are covered
