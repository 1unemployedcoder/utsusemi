# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic scenarios only.
"""The choices' pictures (ruling LR-261, the owner's decision of 2026-12-12: the Steam version's choice pictures): the
lowering of 0x168 puts a CHOICE_PICTURE after the CHOICE for each option the profile lists with an EN picture, its
picture the EN copy's (a derived `choice` key over the option picture's source) and its place the option's at the game's
scale in the screen's centred band; an option the profile does not list keeps its text."""

from __future__ import annotations

import pytest

from test_lower import ADD, ADDR, EQ, JCC, LOCAL, STORE, Asm, lower_one
from utsusemi.bgi import lower_commands as lc
from utsusemi.bgi.lower_emit import LowerError
from utsusemi.ir import model as ir


class _Listed:
    """A profile listing every option of every choice (the scenario is synthetic)."""

    def __init__(self, options: tuple[int, ...]) -> None:
        self.options = options

    def __contains__(self, key: object) -> bool:
        return isinstance(key, tuple) and key[2] in self.options


def _choice(pictures: bool = True) -> Asm:
    a = Asm(frame=36)
    for k, (text, y) in enumerate((("o1", 320), ("o2", 480))):
        a.line().t(LOCAL, 32).push(16 * k + 12).t(ADD).s(text).t(STORE, 2)
        if pictures:
            a.line().t(LOCAL, 32).push(16 * k).t(ADD).s("bg01").t(STORE, 2)
            a.line().t(LOCAL, 32).push(16 * k + 4).t(ADD).push(160).t(STORE, 2)
            a.line().t(LOCAL, 32).push(16 * k + 8).t(ADD).push(y).t(STORE, 2)
    a.line().t(LOCAL, 32).push(2).t(0x168).push(0).t(EQ).t(ADDR, ("label", "x")).t(JCC, 0)
    a.call(0x111).label("x")
    return a


def test_a_choice_lists_the_en_pictures_of_its_options_after_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lc, "_en_choice_pictures", lambda: _Listed((1,)))
    ops = [o for o in lower_one(_choice()).unit.ops() if o.name in ("CHOICE", "CHOICE_PICTURE")]
    assert [o.name for o in ops] == ["CHOICE", "CHOICE_PICTURE"], "the listed option's picture is not after the CHOICE"
    pic = ops[1]
    assert pic["option"] == 1 and pic["place"] == lc.choice_place(160, 480), "the picture's option or place"
    ref = pic["picture"]
    assert isinstance(ref, ir.AssetRef) and ref.identity.startswith("choice:en:"), "the picture is not the EN copy's"


def test_a_choice_whose_options_the_profile_does_not_list_keeps_its_texts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lc, "_en_choice_pictures", lambda: _Listed(()))
    assert "CHOICE_PICTURE" not in [o.name for o in lower_one(_choice()).unit.ops()]
    monkeypatch.setattr(lc, "_en_choice_pictures", lambda: _Listed((0, 1)))
    with pytest.raises(LowerError, match="no name or place"):
        lower_one(_choice(pictures=False))


def test_an_option_place_is_the_game_scale_in_the_centred_band() -> None:
    """The place's halves are signed: an option the copy puts in the rows the band cuts lies above the screen."""
    assert lc.choice_place(160, 320) == 60 | (120 - 44) << 16
    assert lc.choice_place(0, 118) == 0 | 0 << 16
    assert lc.choice_place(0, 0) == 0 | (-44 & 0xFFFF) << 16, "a place above the band is not its negative row"
    with pytest.raises(LowerError, match="leaves the canvas"):
        lc.choice_place(1300, 320)


def test_an_option_of_no_en_picture_the_profile_names_gets_our_plate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling LR-286 (d): an option the profile names as having no EN picture (KoHD's choice) gets a CHOICE_PICTURE all
    the same, its picture a derived `choiceplate`: our label (the option's text, as its hex) on the plate the EN
    pictures the profile lists share, at the option's place."""
    monkeypatch.setattr(lc, "_en_choice_pictures", lambda: _Listed(()))
    monkeypatch.setattr(lc, "_plate_options", lambda: _Listed((0, 1)))
    sibs = (ir.AssetRef("src:a.arc/x:0000000000000001"), ir.AssetRef("src:a.arc/y:0000000000000002"))
    monkeypatch.setattr(lc, "_plate_siblings", lambda _res: sibs)
    ops = [o for o in lower_one(_choice()).unit.ops() if o.name == "CHOICE_PICTURE"]
    assert [o["option"] for o in ops] == [0, 1], "an option of no EN picture has no plate"
    ref = ops[0]["picture"]
    assert isinstance(ref, ir.AssetRef)
    assert ref.identity == f"choiceplate:{b'o1'.hex()}:" + ",".join(s.identity for s in sibs), "the plate's key"
    assert ops[1]["place"] == lc.choice_place(160, 480)
