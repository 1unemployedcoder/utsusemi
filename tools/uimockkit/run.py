# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""A screen's draws (`Screen`), the mock-up's own texts laid out in the pinned faces (`Texts`), uimock.bin (the
sections engine/tests/psp/uimock/main.c reads: a screen's draws, or a ui screen's commands with its backdrops), the run
in PPSSPPHeadless's software renderer, and the checks of what the engine drew: every pixel outside the texts against
the Mac's composite of the same draws (`composite`), and no text over a picture it was not meant to lie on
(`overlaps`)."""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import numpy.typing as npt
from utsusemi.ir import layout
from utsusemi.ir import linebreak as lb
from utsusemi.ir.target import Face, TargetFacts
from utsusemi.psp import atlas as at
from utsusemi.psp import bytecode as bc
from utsusemi.psp import uitext

from . import art

Bytes = npt.NDArray[np.uint8]
W, H = 480, 272
MAGIC = 0x324D4955  # "UIM2"
SEC_END, SEC_BACKDROP, SEC_PICTURE, SEC_FONT, SEC_TEXTS, SEC_SCREEN, SEC_UI = 0, 3, 5, 6, 7, 8, 9
PICTURE, FILL, TEXT, PAGE, PLATE, BACKDROP = 1, 2, 3, 4, 5, 6
BOX = 7  # a text the runtime's ui draws (a ui screen's only): its ink's box, masked and overlap-checked as a text
LOOSE = 8  # a picture the GE scales with its filter (a ui screen's only): composited, left out of the equality
MARGIN = 2  # the mask's margin around a box's ink
LOOSE_MEAN = 3.0  # a loose region's (a picture the GE filters) largest mean difference from its expected pixels
WHITE, BLACK, CLEAR = 0xFFFFFFFF, 0xFF000000, 0x00000000
LINE = lb.Window("choice", 470, 18, 1)  # one line of the mock-up's own texts
RUN_TIMEOUT_S = 120


@dataclass
class Screen:
    """A screen: its draws in order (kind, index, x, y, a, b: main.c's items), the pictures and backdrops they name,
    and the texts (an index into `Texts`) with their widths for the overlap check; a ui screen (`ui`: main.c's UI_*
    commands, `built.Scenario`) is drawn by the runtime's ui from the package, its draws only the composite's (its
    texts' boxes, `box`), its loose regions (`loose`: a picture the GE scales with its filter, left out of the
    equality and checked by their mean difference from their expected pixels) and the manual slots it must find
    used (`slots`: the EBOOT's slot index, uimock.txt)."""

    name: str
    items: list[tuple[int, int, int, int, int, int]] = field(default_factory=list)
    pictures: list[bytes] = field(default_factory=list)
    prems: list[Bytes] = field(default_factory=list)
    backdrops: list[Bytes] = field(default_factory=list)
    widths: dict[int, int] = field(default_factory=dict)
    ui: list[int] = field(default_factory=list)
    loose: list[Bytes] = field(default_factory=list)
    within: list[tuple[int, int, int, int]] = field(default_factory=list)
    slots: tuple[int, ...] = ()

    def pic(self, prem: Bytes, x: int, y: int, level: int = 255) -> None:
        blob = art.encode(prem)
        if blob not in self.pictures:
            self.pictures.append(blob)
            self.prems.append(prem)
        self.items.append((PICTURE, self.pictures.index(blob), x, y, level, 0))

    def box(self, x0: int, y0: int, x1: int, y1: int, within: tuple[int, int, int, int] | None = None) -> None:
        """A text the runtime's ui draws, by its ink's box (a ui screen's); `within`: the picture's rectangle it is
        meant to lie in (its box must lie inside it), else it may meet no picture."""
        if within is not None:
            self.within.append(within)
        self.items.append((BOX, len(self.within) - 1 if within is not None else -1, x0, y0, x1, y1))

    def loose_pic(self, rgb: Bytes, x: int, y: int) -> None:
        """A picture the GE draws scaled with its filter, opaque, as the Mac expects it (a ui screen's)."""
        self.loose.append(rgb)
        self.items.append((LOOSE, len(self.loose) - 1, x, y, 0, 0))

    def fill(self, x: int, y: int, w: int, h: int, abgr: int) -> None:
        self.items.append((FILL, w | h << 16, x, y, abgr, 0))

    def text(self, texts: Texts, s: str, x: int, y: int, colour: int = WHITE, shadow: int = BLACK) -> None:
        i = texts.add(s)
        self.widths[i] = texts.width(s)
        self.items.append((TEXT, i, x, y, colour, shadow))

    def glyphs(self, texts: Texts, page: bc.Page, width: int, x: int, y: int, colour: int, shadow: int) -> None:
        i = texts.add_page(page)
        self.widths[i] = width
        self.items.append((TEXT, i, x, y, colour, shadow))

    def page(self, unit: int, page: int, x: int, y: int, colour: int, shadow: int, plate: bool = False) -> None:
        self.items.append((PLATE if plate else PAGE, unit | page << 16, x, y, colour, shadow))

    def backdrop(self, rgba: Bytes) -> None:
        self.backdrops.append(rgba)
        self.items.append((BACKDROP, len(self.backdrops) - 1, 0, 0, 0, 0))


class Texts:
    """The mock-up's own texts: one line each in the pinned faces (`uitext`'s line layout), or pages given whole; their
    font pack (an atlas of exactly their glyphs) and block once every screen is built."""

    def __init__(self, facts: TargetFacts, fonts: Mapping[Face, Path]) -> None:
        self.facts, self.fonts = facts, fonts
        self.pages: list[bc.Page] = []
        self.keys: dict[str, int] = {}

    def add(self, s: str) -> int:
        if s not in self.keys:
            self.keys[s] = len(self.pages)
            self.pages.append(uitext._page(self.facts, len(self.pages), s, LINE))
        return self.keys[s]

    def add_page(self, page: bc.Page) -> int:
        self.pages.append(page)
        return len(self.pages) - 1

    def width(self, s: str) -> int:
        cells = lb.measure(self.facts, s, "latin", "body", "mock")
        return 0 if not cells else -(-(cells[-1].pen + cells[-1].advance) // lb.SUBPX)

    def build(self) -> tuple[list[bytes], bytes]:
        keys = at.used((g.face, g.size, g.cp) for p in self.pages for g in p.glyphs)
        atl = at.build(keys, self.fonts)
        assets = [atl.table()] + [atl.page_asset(i).blob() for i in range(len(atl.pages))]
        return assets, uitext.block(self.pages, atl.glyph_id)


def plate_page(facts: TargetFacts, name: str) -> tuple[bc.Page, int]:
    """A speaker's name laid out as the layout pass lays a name plate (`layout.speaker_run`: the plate size, the
    plate's line), as a page of the mock-up's texts, and its width."""
    from utsusemi.ir.text import Text

    run = layout.speaker_run(facts, Text("mock:0", "msg", "en", "en", ("x",), name))
    glyphs = tuple(bc.Glyph(g.face, g.size, g.cp, g.x, g.y, 0) for g in run)
    width = max((g.x + 20 for g in run), default=0)
    return bc.Page("plate", "choice", "en", glyphs), width


def a64(n: int) -> int:
    return (n + 63) & ~63


def section(body: bytearray, kind: int, index: int, data: bytes) -> None:
    """A section: its 16-byte head (kind, bytes, index, spare) and its bytes, the next one 64-aligned."""
    body += struct.pack("<4I", kind, len(data), index, 0) + data
    body += b"\0" * (a64(len(body)) - len(body))


def uimock_bin(sc: Screen, font: list[bytes], block: bytes) -> bytes:
    """uimock.bin of one screen: the magic, the mock-up's font and texts, its pictures, its backdrops, its draws; a ui
    screen's only its backdrops and its commands (ui draws from the package, the rest of the memory its cache's)."""
    body = bytearray(struct.pack("<I", MAGIC) + b"\0" * 60)
    if not sc.ui and any(it[0] in (BOX, LOOSE) for it in sc.items):
        raise ValueError(f"{sc.name}: a box or a loose picture is a ui screen's only")
    if not sc.ui:
        for i, a in enumerate(font):
            section(body, SEC_FONT, i, a)
        section(body, SEC_TEXTS, 0, block)
        for k, p in enumerate(sc.pictures):
            section(body, SEC_PICTURE, k, p)
    for k, b in enumerate(sc.backdrops):
        section(body, SEC_BACKDROP, k, np.ascontiguousarray(b).tobytes())
    if sc.ui:
        section(body, SEC_UI, 0, struct.pack(f"<{len(sc.ui)}I", *sc.ui))
    else:
        section(body, SEC_SCREEN, 0, b"".join(struct.pack("<2I2i2I", *it) for it in sc.items))
    body += struct.pack("<4I", SEC_END, 0, 0, 0)
    return bytes(body)


def composite(sc: Screen) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.bool_]]:
    """What the screen's draws make with the texts left out (premultiplied over, as the GE blends) and the mask of the
    texts' boxes (a line of ours, a package page's three rows, a ui text's ink with a margin) and the loose regions: the
    engine's frame must equal it outside the mask."""
    f = np.zeros((H, W, 3), np.float64)
    mask = np.zeros((H, W), bool)
    for kind, idx, x, y, a, _b in sc.items:
        if kind == PICTURE:
            p = sc.prems[idx].astype(np.float64) * (a / 255.0)
            h, w = p.shape[:2]
            x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
            if x1 > x0 and y1 > y0:
                q = p[y0 - y : y1 - y, x0 - x : x1 - x]
                f[y0:y1, x0:x1] = q[..., :3] + f[y0:y1, x0:x1] * (1 - q[..., 3:] / 255.0)
        elif kind == FILL:
            w, h = idx & 0xFFFF, idx >> 16
            c = np.array([(a >> s) & 0xFF for s in (0, 8, 16)], np.float64)
            f[y : y + h, x : x + w] = c + f[y : y + h, x : x + w] * (1 - ((a >> 24) & 0xFF) / 255.0)
        elif kind == BACKDROP:
            f[:] = sc.backdrops[idx][..., :3]
        elif kind == BOX:
            mask[max(y - MARGIN, 0) : _b + MARGIN, max(x - MARGIN, 0) : a + MARGIN] = True
        elif kind == LOOSE:
            h, w = sc.loose[idx].shape[:2]
            f[y : y + h, x : x + w] = sc.loose[idx][: H - y, : W - x, :3]
            mask[y : y + h, x : x + w] = True
        else:
            mask[max(y - 4, 0) : y + (62 if kind == PAGE else 26), max(x - 4, 0) :] = True
    return f, mask


def overlaps(sc: Screen, inside: frozenset[int] = frozenset()) -> list[str]:
    """Each text whose line box meets a picture that is not a backdrop (half the screen or more) or leaves the screen;
    `inside` the texts meant to lie on a picture (a slot's date on its row). A fill of the whole screen (a dim) starts
    a layer: a text is checked against the pictures of its own layer, not those dimmed under it (the question before
    leaving over the screen it is asked on)."""
    layer, layers = 0, []
    for kind, idx, x, y, _a, _b in sc.items:
        layer += 1 if kind == FILL and idx == W | H << 16 and (x, y) == (0, 0) else 0
        layers.append(layer)
    boxes = []
    for (kind, idx, x, y, _a, _b), lay in zip(sc.items, layers, strict=True):
        if kind == PICTURE:
            h, w = sc.prems[idx].shape[:2]
            if w * h < W * H // 2:
                boxes.append((x, y, x + w, y + h, lay))
    out = []
    for (kind, idx, x, y, a, b), lay in zip(sc.items, layers, strict=True):
        if kind not in (TEXT, BOX):
            continue
        t = (x, y, a, b) if kind == BOX else (x, y, x + sc.widths.get(idx, 0), y + 18)
        if t[0] < 0 or t[1] < 0 or t[2] > W or t[3] > H:
            out.append(f"{sc.name}: a text at ({x}, {y}) leaves the screen")
        if kind == BOX and idx >= 0:
            r = sc.within[idx]
            if t[0] < r[0] or t[1] < r[1] or t[2] > r[2] or t[3] > r[3]:
                out.append(f"{sc.name}: a text at ({x}, {y}) leaves its picture at {r[:2]}")
            continue
        if kind == TEXT and idx in inside:
            continue
        out += [
            f"{sc.name}: a text at ({x}, {y}) meets a picture at {p[:2]}"
            for p in boxes
            if p[4] == lay and t[0] < p[2] and p[0] < t[2] and t[1] < p[3] and p[1] < t[3]
        ]
    return out


def slots_used(status: str) -> tuple[int, ...]:
    """The manual slots the EBOOT's slot index found holding a save (uimock.txt's uimock.slot.<k> lines)."""
    return tuple(sorted(int(m) for m in re.findall(r"uimock\.slot\.(\d+)=", status)))


@dataclass(frozen=True)
class Result:
    """A screen's run: whether the engine drew it, its frame, and the share of pixels outside the texts within 3 levels
    of the composite, their largest difference, the share of the texts' boxes the texts changed and the loose regions'
    largest mean difference."""

    name: str
    ok: bool
    status: str
    frame: Bytes | None = None
    equal: float = 0.0
    worst: int = 0
    inked: float = 0.0
    loose: float = 0.0


def run(sc: Screen, font: list[bytes], block: bytes, eboot: Path, package: Path, headless: Path, work: Path) -> Result:
    """The screen drawn by the uimock EBOOT in PPSSPPHeadless (its own HOME under `work`, the package's packs linked
    beside it), checked against its composite."""
    game = work / "home/.ppsspp/PSP/GAME/utsusemi_uimock"
    shutil.rmtree(work, ignore_errors=True)
    game.mkdir(parents=True)
    shutil.copy(eboot, game / "EBOOT.PBP")
    for f in sorted(package.glob("*.usp")):
        (game / f.name).symlink_to(f)
    (game / "uimock.bin").write_bytes(uimock_bin(sc, font, block))
    try:
        subprocess.run(
            [str(headless), "--graphics=software", f"--timeout={RUN_TIMEOUT_S}", str(game / "EBOOT.PBP")],
            env={**os.environ, "HOME": str(work / "home")},
            capture_output=True,
            timeout=RUN_TIMEOUT_S + 60,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Result(sc.name, False, "the emulator did not end")
    txt = game / "uimock.txt"
    status = " ".join(txt.read_text().split()) if txt.is_file() else "no results"
    raw = game / "uimock_s0.raw"
    if "uimock.ok=1" not in status or not raw.is_file():
        return Result(sc.name, False, status)
    px = np.frombuffer(raw.read_bytes(), np.uint8).reshape(H, W, 4).copy()
    px[..., 3] = 255
    want, mask = composite(sc)
    d = np.abs(px[..., :3].astype(np.float64) - want).max(axis=2)
    outside = d[~mask]
    inked = float((d[mask] > 24).mean()) if mask.any() else 0.0
    regions = [(x, y, sc.loose[i].shape) for k, i, x, y, _a, _b in sc.items if k == LOOSE]
    loose = max((float(np.abs(px[y : y + s[0], x : x + s[1], :3] - want[y : y + s[0], x : x + s[1]]).mean())
                 for x, y, s in regions), default=0.0)  # fmt: skip
    return Result(sc.name, True, status, px, float((outside <= 3).mean()), int(outside.max()), inked, loose)
