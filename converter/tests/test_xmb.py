# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""How the installed game shows on the PSP's XMB (utsusemi.psp.xmb, psp.pbp, cli.xmbart; the owner's request of
2026-12-19): the runtime's EBOOT repacked with the game's title, an icon and a background cut from a title picture - its
program and data parts byte for byte, every other field of its PARAM.SFO kept, the same bytes each time -, the PNGs in
the one form the PSP is known to take, the icon's window holding the logo whole, and a copy without its title picture
refused."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np
import pytest

from test_makepsp import eboot, sfo
from utsusemi.bgi import interface
from utsusemi.bgi.profiles.subahibi import interface as pi
from utsusemi.cli import xmbart
from utsusemi.gen import params
from utsusemi.psp import pbp, uimenu, xmb

LOGO = (100, 60, 700, 300)
TITLE = "Zq Game ~Second~"


def picture() -> np.ndarray:
    """A synthetic 1280 x 960 title picture: a ramp, with a "logo" of one colour in LOGO."""
    y, x = np.mgrid[0:960, 0:1280]
    out = np.stack([x // 5, y // 4, (x + y) // 9, np.full_like(x, 255)], axis=2).astype(np.uint8)
    out[LOGO[1] : LOGO[3], LOGO[0] : LOGO[2], :3] = (250, 10, 10)
    return out


def pixels(png: bytes) -> np.ndarray:
    """A PNG's pixels by a reader of the test's own: 8-bit RGB, not interlaced, no filter, every CRC right."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    at, chunks = 8, []
    while at < len(png):
        n = struct.unpack_from(">I", png, at)[0]
        body = png[at + 4 : at + 8 + n]
        assert struct.unpack_from(">I", png, at + 8 + n)[0] == zlib.crc32(body)
        chunks.append((body[:4], body[4:]))
        at += 12 + n
    assert [c[0] for c in chunks] == [b"IHDR", b"IDAT", b"IEND"]
    w, h, *form = struct.unpack(">IIBBBBB", chunks[0][1])
    assert form == [8, 2, 0, 0, 0]
    raw = np.frombuffer(zlib.decompress(chunks[1][1]), np.uint8).reshape(h, 1 + 3 * w)
    assert not raw[:, 0].any()
    return raw[:, 1:].reshape(h, w, 3)


def program(tmp_path: Path) -> bytes:
    """A PBP as the runtime's build packs it: PARAM.SFO, then only DATA.PSP and DATA.PSAR."""
    param = sfo({"CATEGORY": "MG", "DISC_ID": "ZQ00001", "TITLE": pbp.PRODUCT_TITLE, "ZQ": "last"})
    at = 40 + len(param)
    return b"\x00PBP" + struct.pack("<9I", 0x10000, 40, *[at] * 6, at + 7) + param + b"~PSPzq\x01" + b"data of zq"


def test_the_repacked_program_is_the_same_program_under_the_games_title(tmp_path: Path) -> None:
    old = program(tmp_path)
    new = xmb.dressed(old, TITLE, picture(), LOGO, 12)
    was, now = pbp.parts(old), pbp.parts(new)
    assert now["DATA.PSP"] == was["DATA.PSP"] == b"~PSPzq\x01" and now["DATA.PSAR"] == b"data of zq"
    assert [k for k, v in now.items() if v] == ["PARAM.SFO", "ICON0.PNG", "PIC1.PNG", "DATA.PSP", "DATA.PSAR"]
    assert new[:8] == old[:8]
    fields = pbp.sfo_entries(now["PARAM.SFO"])
    assert fields == {**pbp.sfo_entries(was["PARAM.SFO"]), "TITLE": TITLE}
    assert struct.unpack_from("<8I", new, 8)[6] % 16 == 0  # the program starts on a 16-byte boundary
    assert xmb.dressed(old, TITLE, picture(), LOGO, 12) == new
    (tmp_path / "x.pbp").write_bytes(new)
    assert pbp.check_product(tmp_path / "x.pbp") is not None  # what make-psp is given is the runtime's own build


def test_a_title_longer_or_shorter_than_the_old_one_and_one_too_long(tmp_path: Path) -> None:
    param = pbp.parts(program(tmp_path))["PARAM.SFO"]
    for title in ("Z", "A title longer than the runtime's own one by far"):
        assert pbp.sfo_entries(pbp.with_title(param, title))["TITLE"] == title
    assert pbp.with_title(pbp.with_title(param, TITLE), pbp.PRODUCT_TITLE) == pbp.with_title(param, pbp.PRODUCT_TITLE)
    with pytest.raises(pbp.PbpError, match="128"):
        pbp.with_title(param, "z" * 128)
    with pytest.raises(pbp.PbpError, match="no TITLE"):
        pbp.with_title(sfo({"CATEGORY": "MG"}), TITLE)


def test_the_pictures_are_of_the_xmbs_sizes_in_the_form_the_psp_has_taken() -> None:
    icon, back = xmb.icon0(picture(), LOGO), xmb.pic1(picture(), 12)
    assert pixels(icon).shape == (80, 144, 3) and pixels(back).shape == (272, 480, 3)
    assert len(icon) == params.RUNTIME_SAVE_PARAMS_ICON0_BYTES  # the form and size of our saves' icon (Stage 0)
    assert np.array_equal(pixels(back), uimenu._band(picture(), 12)[..., :3])  # the game's own title background


def test_the_icons_window_holds_the_logo_whole() -> None:
    x0, y0, w, h = xmb.window(LOGO, 1280, 960)
    assert w * 5 == h * 9 and x0 >= 0 and y0 >= 0
    assert x0 < LOGO[0] and y0 < LOGO[1] and x0 + w > LOGO[2] and y0 + h > LOGO[3]
    got = pixels(xmb.icon0(picture(), LOGO)).astype(int)
    red = (got[..., 0] > 200) & (got[..., 1] < 60)
    ys, xs = np.nonzero(red)
    assert xs.min() > 0 and xs.max() < 143 and ys.min() > 0 and ys.max() < 79  # a border of the picture all around
    assert abs((xs.max() - xs.min() + 1) - 600 * 144 / w) <= 2
    with pytest.raises(xmb.XmbError, match="logo"):
        xmb.window((0, 0, 1280, 900), 1280, 960)


@pytest.mark.parametrize("bad", [(959, 1280, 4), (960, 1280, 3)])
def test_a_title_picture_of_another_form_is_refused(bad: tuple[int, int, int]) -> None:
    with pytest.raises(xmb.XmbError, match="title picture"):
        xmb.icon0(np.full(bad, 255, np.uint8), LOGO)
    with pytest.raises(xmb.XmbError, match="opaque"):
        xmb.pic1(np.zeros((960, 1280, 4), np.uint8), 12)


def test_the_profiles_facts_fit_both_title_pictures() -> None:
    """The logo's box of each copy (measured) lies in the icon's window and in the background's band."""
    for facts in (xmbart.JP, xmbart.EN):
        x0, y0, w, h = xmb.window(facts.logo, 1280, 960)
        lx0, ly0, lx1, ly1 = facts.logo
        assert x0 <= lx0 and y0 <= ly0 and x0 + w >= lx1 and y0 + h >= ly1
        assert facts.band * 8 / 3 <= ly0 and (facts.band + 272) * 8 / 3 >= ly1
    assert pi.GAME_TITLE.isascii() and len(pi.GAME_TITLE) < 128


def test_a_copy_without_its_title_picture_is_refused_clearly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def lacks(game: Path, names: list[str]) -> dict[str, np.ndarray]:
        raise interface.InterfaceError(f"the system archive lacks the pictures {', '.join(names)}")

    given = eboot(tmp_path / "EBOOT.PBP", pbp.PRODUCT_TITLE)
    monkeypatch.setattr(interface, "pictures", lacks)
    with pytest.raises(xmb.XmbError, match=r"title picture.*icon on the PSP"):
        xmbart.program(given, tmp_path, xmbart.JP)
    asked: list[list[str]] = []

    def holds(game: Path, names: list[str]) -> dict[str, np.ndarray]:
        asked.append(names)
        return {names[0]: picture()}

    monkeypatch.setattr(interface, "pictures", holds)
    (tmp_path / "new.pbp").write_bytes(xmbart.program(given, tmp_path, xmbart.EN))
    assert pbp.param_sfo(tmp_path / "new.pbp")["TITLE"] == pi.GAME_TITLE and asked == [[pi.TITLE_BACKGROUND]]
