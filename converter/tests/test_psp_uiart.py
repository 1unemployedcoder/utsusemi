# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (invented pictures and names).
"""The interface pieces (`bgi.interface`, `psp.uiart`, formats.toml `[ui.layout]`, ui.md section 2): a piece found in
the copy by its name's hash and cut to the original's rectangle, relaid to its screen rectangle (its fixed bands at the
width scale, its stretch band taking the rest), every text area inside its piece, the layout the pack holds as the ui
class's asset 0 with the pieces at ids 1 to its count, and the re-read's checks, each check with its seeded error
(R15)."""

from __future__ import annotations

import dataclasses
import struct
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from utsusemi.bgi import interface as bi
from utsusemi.bgi.arc import build_archive
from utsusemi.bgi.profiles.subahibi.interface import Piece as ProfilePiece
from utsusemi.cli import synthpkg
from utsusemi.common import name_hash
from utsusemi.gen import formats as gf
from utsusemi.gen import params
from utsusemi.psp import pack as pk
from utsusemi.psp import package, reread, texture, uiart
from utsusemi.psp import resample as rs

INK = (0xFF000000, 0xFFFFFFFF)  # black text, a white shadow


def stripes(w: int, h: int) -> np.ndarray:
    """Straight opaque RGBA: rows 0-9 red-ish, 10-29 a grey ramp, 30-39 blue-ish, columns striped."""
    y, x = np.mgrid[0:h, 0:w]
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[..., 0] = np.where(y < 10, 200, 40) + (x % 4) * 10
    rgba[..., 1] = np.clip(60 + y * 3, 0, 255)
    rgba[..., 2] = np.where(y >= 30, 220, 30)
    rgba[..., 3] = 255
    return rgba


def raw(rgba: np.ndarray) -> bytes:
    """A raw 32-bit picture of the copies' container (picture.raw_header: w, h, bpp, two extra words, BGRA rows)."""
    h, w = rgba.shape[:2]
    bgra = rgba[..., [2, 1, 0, 3]].tobytes()
    return struct.pack("<HHIII", w, h, 32, 0, 0) + bgra


def test_relay_keeps_the_fixed_bands_at_the_width_scale() -> None:
    """The rows above and below the stretch band are the bands alone resampled at the width scale (their own rows,
    exactly), the band takes the height left, and the piece is the rectangle's size."""
    src = stripes(80, 40)
    out = uiart.relay(src, (10, 30), 40, 14)
    assert out.shape == (14, 40, 4)
    half = rs.premultiplied(src)
    top = rs.quantised(
        rs.resample(half[:10], rs.Axis(5, Fraction(0), Fraction(2)), rs.Axis(40, Fraction(0), Fraction(2)))
    )
    bottom = rs.quantised(
        rs.resample(half[30:], rs.Axis(5, Fraction(0), Fraction(2)), rs.Axis(40, Fraction(0), Fraction(2)))
    )
    assert np.array_equal(out[:5], top) and np.array_equal(out[-5:], bottom)
    assert int(out[5:9, :, 2].max()) < 100 and int(out[:5, :, 0].min()) > 150  # the band's rows sit between them


def test_relay_fails_when_the_fixed_bands_fill_the_piece() -> None:
    """A rectangle whose height the fixed bands alone fill leaves the band no row: an error, not a squashed piece."""
    uiart.relay(stripes(80, 40), (10, 30), 40, 11)  # one row left for the band
    with pytest.raises(uiart.UiArtError, match="no room for its stretch band"):
        uiart.relay(stripes(80, 40), (10, 30), 40, 10)


def test_every_text_area_lies_inside_its_piece() -> None:
    """The ADV frame holds the ADV text area and the name plate, the NVL backdrop the NVL text area; a piece moved off
    one of them fails, naming the area."""
    for role, (x, y, w, h) in uiart.RECTS.items():
        uiart.check_text(uiart.Relaid(role, np.zeros((h, w, 4), np.uint8), x, y))
    x, y, w, h = uiart.RECTS["adv_frame"]
    with pytest.raises(uiart.UiArtError, match="text area"):
        uiart.check_text(uiart.Relaid("adv_frame", np.zeros((h, w, 4), np.uint8), x, y + 13))


def test_layout_names_the_pieces_in_piece_order() -> None:
    """The layout's items in piece order, each with its place; a piece given twice or one the layout does not know
    fails."""
    rel = uiart.relaid({"nvl_frame": (stripes(80, 60), (20, 40), INK), "adv_frame": (stripes(120, 40), (10, 30), INK)})
    assert [r.role for r in rel] == ["adv_frame", "nvl_frame"]
    b = uiart.layout(rel)
    assert gf.UiLayout.unpack(b).count == 2
    item = gf.UiLayoutItem.unpack(b, gf.UiLayout.FORMAT.size)
    assert (item.piece, item.x, item.y) == (gf.UI_LAYOUT_PIECES_ADV_FRAME, *uiart.RECTS["adv_frame"][:2])
    assert (item.colour, item.shadow) == INK  # the window's text colours over the piece
    with pytest.raises(uiart.UiArtError, match="at most once"):
        uiart.layout([rel[0], rel[0]])
    with pytest.raises(uiart.UiArtError, match="does not know"):
        uiart.relaid({"menu_frame": (stripes(80, 40), (10, 30), INK)})


def test_a_piece_is_one_8888_frame_at_native_scale() -> None:
    """The picture asset of a piece: 8888 even where a palette would hold it, native scale, its frame the rectangle."""
    flat = np.zeros((84, 472, 4), np.uint8)
    flat[..., 3] = 255
    h, frames = texture.decode(uiart.encode(uiart.Relaid("adv_frame", flat, 4, 184)))
    assert (h.format, h.frames, h.full_w, h.full_h) == (0, 1, 472, 84)
    assert h.stored_scale == rs.scale16(rs.NATIVE) and np.array_equal(frames[0], flat)


def test_the_pieces_past_the_art_room_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    """ui's arena's art room bounds the pieces' pictures (runtime.ui.params.art.bytes)."""
    pieces = {"adv_frame": (stripes(120, 40), (10, 30), INK)}
    _, blobs = uiart.assets(pieces)
    monkeypatch.setattr(params, "RUNTIME_UI_PARAMS_ART_BYTES", uiart.art_bytes(blobs) - 1)
    with pytest.raises(uiart.UiArtError, match="art room"):
        uiart.assets(pieces)


def test_the_copy_s_pieces_are_found_by_their_names_hashes(tmp_path: Path) -> None:
    """The system archive by its name's hash, a piece by its entry name's hash, cut to its rectangle; a rectangle or a
    band outside the picture, or a piece the archive lacks, fails."""
    pic = stripes(90, 50)
    (tmp_path / "sys.arc").write_bytes(build_archive([("frame_a", raw(pic)), ("other", raw(stripes(4, 4)))]))
    profile = {"adv_frame": ProfilePiece(name_hash("frame_a"), (5, 3, 80, 40), (10, 30), "test", (1, 2))}
    got = bi.pieces(tmp_path, profile, name_hash("sys.arc"))
    assert got["adv_frame"].stretch == (10, 30) and np.array_equal(got["adv_frame"].rgba, pic[3:43, 5:85])
    assert got["adv_frame"].text == (1, 2)
    with pytest.raises(bi.InterfaceError, match="outside"):
        bi.pieces(
            tmp_path,
            {"adv_frame": ProfilePiece(name_hash("frame_a"), (20, 3, 80, 40), (10, 30), "t")},
            name_hash("sys.arc"),
        )
    with pytest.raises(bi.InterfaceError, match="stretch band"):
        bi.pieces(
            tmp_path,
            {"adv_frame": ProfilePiece(name_hash("frame_a"), (5, 3, 80, 40), (10, 41), "t")},
            name_hash("sys.arc"),
        )
    with pytest.raises(bi.InterfaceError, match="lacks"):
        bi.pieces(
            tmp_path, {"adv_frame": ProfilePiece(name_hash("nothing"), (0, 0, 4, 4), (1, 2), "t")}, name_hash("sys.arc")
        )
    with pytest.raises(bi.InterfaceError, match="0 archives"):
        bi.pieces(tmp_path, profile, name_hash("elsewhere.arc"))


@pytest.fixture(scope="module")
def synthetic() -> pk.Package:
    from utsusemi.psp import target as tg

    return synthpkg.build(tg.verified_fonts())


def test_the_pack_puts_the_layout_first_and_the_pieces_after_it(synthetic: pk.Package) -> None:
    """The ui class's asset 0 is the layout, its pieces' pictures follow at ids 1 to its count; the re-read accepts the
    package."""
    ui0 = pk.asset_id("ui", 0)
    assert synthetic.kinds[ui0] == "layout"
    assert [synthetic.kinds[ui0 + 1 + k] for k in range(2)] == ["picture", "picture"]
    reread.reread(synthetic.stamped(bytes(range(16))), synthetic.identities, synthetic.kinds)


def _seeded(synthetic: pk.Package, aid: int, kind: str | None = None) -> dict[int, str]:
    kinds = dict(synthetic.kinds)
    if kind is not None:
        kinds[aid] = kind
    return kinds


def test_the_reread_fails_a_ui_pack_without_its_layout(synthetic: pk.Package) -> None:
    """Seed: the ui class's asset 0 named another kind; the re-read fails for the reason."""
    kinds = _seeded(synthetic, pk.asset_id("ui", 0), "menu")
    with pytest.raises(reread.RereadError, match="no interface layout"):
        reread.reread(synthetic.stamped(bytes(range(16))), synthetic.identities, kinds)


def test_the_pack_fails_a_layout_whose_count_is_not_its_pieces() -> None:
    """A layout naming two pieces given one picture fails before anything is laid out."""
    from utsusemi.psp import target as tg
    from utsusemi.psp import textlist

    s = synthpkg.script()
    layout, blobs = synthpkg.interface()
    fonts = tg.verified_fonts()
    f, texts, _ = package.text(fonts, tg.PspTarget(fonts), s.units, s.characters, textlist.fading(s.speeds))
    with pytest.raises(pk.PackError, match="2 pieces given 1"):
        pk.build(s, f, [], texts=texts, interface=pk.Interface(layout, blobs[:1]))


def test_the_reread_fails_a_piece_not_drawn_1_to_1() -> None:
    """Seed: the layout's first piece a picture at canvas scale instead of native (the runtime draws pieces 1:1); the
    re-read fails for the reason."""
    from utsusemi.psp import target as tg
    from utsusemi.psp import textlist

    s = synthpkg.script()
    layout, blobs = synthpkg.interface()
    flat = np.full((20, 40, 4), 255, np.uint8)
    canvas = texture.encode(texture.place([flat], Fraction(1)), indexed=False).blob()
    fonts = tg.verified_fonts()
    f, texts, _ = package.text(fonts, tg.PspTarget(fonts), s.units, s.characters, textlist.fading(s.speeds))
    bad = pk.build(s, f, synthpkg._assets(), texts=texts, interface=pk.Interface(layout, [canvas, blobs[1]]))
    with pytest.raises(reread.RereadError, match="native scale"):
        reread.reread(bad.stamped(bytes(range(16))), bad.identities, bad.kinds)


def test_the_layout_carries_the_menus_art_and_the_reread_refuses_an_item_outside_its_picture() -> None:
    """The menus' art (ruling LR-261): the layout's art items after its pieces, their sheets the ui class's pictures
    after the pieces'; the package re-reads. Seed: an item's rectangle one row past its picture; the re-read fails for
    the reason."""
    from utsusemi.gen import formats as gf
    from utsusemi.psp import target as tg
    from utsusemi.psp import textlist, uiart, uimenu

    s = synthpkg.script()
    layout, blobs = synthpkg.interface()
    fonts = tg.verified_fonts()
    f, texts, _ = package.text(fonts, tg.PspTarget(fonts), s.units, s.characters, textlist.fading(s.speeds))
    sheet = np.full((40, 90, 4), 200, np.uint8)
    els = [uimenu.Element("config_bg", 0, sheet, 0, 0), uimenu.Element("config_choice", 1, sheet[:10, :30], 5, 6, 4, 1)]
    first = 1 + gf.UiLayout.unpack(layout).count
    sh = uimenu.sheets([els], first)

    def built(items: list[bytes]) -> pk.Package:
        art = (uiart.with_art(layout, items), blobs)
        return pk.build(s, f, synthpkg._assets(), texts=texts, interface=pk.Interface(*art, sh.pictures))

    good = built(list(sh.items))
    assert reread.reread(good.stamped(bytes(range(16))), good.identities, good.kinds)
    it = gf.UiArt.unpack(sh.items[1])
    head = gf.AssetPicture.unpack(sh.pictures[it.asset - first])
    past = dataclasses.replace(it, sy=head.full_h - it.h + 1).pack()
    bad = built([sh.items[0], past])
    with pytest.raises(reread.RereadError, match="outside its picture"):
        reread.reread(bad.stamped(bytes(range(16))), bad.identities, bad.kinds)
