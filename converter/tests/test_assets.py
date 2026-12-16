# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Source asset identity (utsusemi.bgi.assets, ADR-0090) on synthetic copies: the lookup group of an
archive, the entry a name resolves to by the profile's precedence, the shadowed copies, and the key table
that refuses a duplicate key or a key of a shadowed entry (INV-DATA-7)."""

from pathlib import Path
from typing import Any

import pytest

import synthetic
from encoders import cbg1_encode, fake_vorbis_ogg
from utsusemi.bgi import assets, inventory, movie, sound, ui
from utsusemi.bgi.arc import build_archive
from utsusemi.common import key_hash

KEY = synthetic.key()

PIC_A = cbg1_encode(bytes((i * 7) & 0xFF for i in range(48)), 4, 4, 24)
PIC_B = cbg1_encode(bytes((i * 11 + 3) & 0xFF for i in range(48)), 4, 4, 24)


def _sound(frames: int) -> bytes:
    return sound.build_bw(fake_vorbis_ogg(1, 44100, frames), frames=frames, rate=44100, channels=1)


def write_copy(game: Path) -> Path:
    """Archives written in reverse name order (the lookup follows names, not creation): `pic` in two
    picture archives with other content, `mask` twice in one archive, `snd` in a voice and in a music
    archive (two groups: two assets), and a system archive outside every pattern."""
    game.mkdir()
    files = [
        ("pictures.arc", [("pic", PIC_B)]),
        ("data05011.arc", [("snd", _sound(4410))]),
        ("data04014.arc", [("snd", _sound(8820))]),
        ("data02998.arc", [("mask", PIC_A), ("mask", PIC_A)]),
        ("data02020.arc", [("pic", PIC_B)]),
        ("data02010.arc", [("pic", PIC_A), ("other", PIC_B)]),
    ]
    for name, items in files:
        (game / name).write_bytes(build_archive(items))
    return game


def test_groups_follow_the_profile_patterns() -> None:
    assert assets.group_of("data02998.arc") == "data02xxx.arc"
    assert assets.group_of("data04081.arc") == "data04xxx.arc"
    assert assets.group_of("pictures.arc") == "pictures.arc"  # no pattern: a group of its own
    assert assets.group_of("data0201.arc") == "data0201.arc"  # a pattern matches names of its length only
    assert assets.groups_of("data02102.arc", named=True) == ("data02xxx.arc", "data02102.arc")
    assert assets.groups_of("pictures.arc", named=True) == ("pictures.arc",)
    assert assets.groups_of("data02102.arc", named=False) == ("data02xxx.arc",)


def test_a_lookup_group_is_what_a_load_names(tmp_path: Path) -> None:
    """INV-DATA-7 (ruling Bi-7): a movie's load names the archive that holds it, so a movie entry is searched
    in that archive alone besides its pattern's archives: shadowed in the pattern's group, it is still loaded,
    gets a key and resolves by the archive's name; another entry of that archive, which no load names by the
    archive, stays shadowed."""
    game = tmp_path / "game"
    game.mkdir()
    film = movie.MPEG_PS + bytes(60)  # a movie's first bytes (the lookup reads nothing more)
    (game / "data02010.arc").write_bytes(build_archive([("op", PIC_A), ("pic", PIC_A)]))
    (game / "data02102.arc").write_bytes(build_archive([("op", film), ("pic", PIC_B)]))
    c = assets.scan(game)
    film_entry = c.resolve("data02102.arc", "op")
    assert film_entry is not None and film_entry.groups == ("data02xxx.arc", "data02102.arc")
    assert c.is_loaded(film_entry) and film_entry.ref == "data02102.arc#0"
    pattern = c.resolve("data02xxx.arc", "op")
    assert pattern is not None and pattern.ref == "data02010.arc#0"  # the pattern's load: the first archive
    assert {e.ref: f.ref for e, f in c.shadowed.items()} == {"data02102.arc#1": "data02010.arc#1"}
    keys = {e: assets.source_key(e, assets.digest(e.ref.encode()), "0" * 16) for e in c.entries if c.is_loaded(e)}
    assert assets.KeyTable.build(c, keys).by_key[keys[film_entry]] == film_entry
    (game / "data02102.arc").write_bytes(build_archive([("op", PIC_B), ("pic", PIC_B)]))  # no movie: no own group
    c = assets.scan(game)
    assert {e.ref: f.ref for e, f in c.shadowed.items()} == {
        "data02102.arc#0": "data02010.arc#0",
        "data02102.arc#1": "data02010.arc#1",
    }


def test_a_shadowed_entry_resolves_to_the_copy_the_engine_loads(tmp_path: Path) -> None:
    """INV-DATA-7: the first archive by name, then the first entry, within the lookup group."""
    c = assets.scan(write_copy(tmp_path / "game"))
    pic = c.resolve("data02xxx.arc", "PIC")
    assert pic is not None and (pic.archive, pic.index) == ("data02010.arc", 0)
    shadowed = {e.ref: first.ref for e, first in c.shadowed.items()}
    assert shadowed == {"data02020.arc#0": "data02010.arc#0", "data02998.arc#1": "data02998.arc#0"}
    voice, music = c.resolve("data04xxx.arc", "snd"), c.resolve("data05xxx.arc", "snd")
    assert voice is not None and music is not None and voice.archive != music.archive  # two groups, two assets
    assert c.resolve("data05xxx.arc", "other") is None  # a picture archive is not searched for music
    system = c.resolve("pictures.arc", "pic")
    assert system is not None and system.archive == "pictures.arc" and c.is_loaded(system)


def test_two_names_of_one_group_that_differ_only_in_case_are_refused() -> None:
    """INV-DATA-7 (the critic's m6 of wave 1): how the engine compares case is not measured, so a lookup group
    holding two names that differ only in case is refused, never resolved by an assumed rule; in two groups
    such names are two assets."""
    pic, big = assets.Listing("data02010.arc", ("pic",), (False,)), assets.Listing("data02020.arc", ("PIC",), (False,))
    with pytest.raises(assets.AssetError, match=r"differ only in case: \['data02xxx.arc'\]"):
        assets.Catalog.build([pic, big])
    with pytest.raises(assets.AssetError, match="differ only in case"):
        assets.Catalog.build([assets.Listing("data02010.arc", ("pic", "Pic"), (False, False))])
    c = assets.Catalog.build([pic, assets.Listing("data04014.arc", ("PIC",), (False,))])
    assert c.shadowed == {} and c.resolve("data02xxx.arc", "PIC") == c.resolve("data02xxx.arc", "pic")


def test_the_key_table_refuses_duplicates_and_shadowed_entries(tmp_path: Path) -> None:
    """INV-DATA-7: one key names exactly one content; a shadowed entry gets no key."""
    c = assets.scan(write_copy(tmp_path / "game"))
    loaded = {e: e for e in c.entries if c.is_loaded(e)}
    digest = {e: assets.digest(f"{e.ref}".encode()) for e in c.entries}
    keys = {e: assets.source_key(e, digest[e], "0" * 16) for e in loaded}
    table = assets.KeyTable.build(c, keys)
    pic = c.resolve("data02xxx.arc", "pic")
    assert pic is not None and table.by_key[keys[pic]] == pic
    assert keys[pic].startswith("src:data02010.arc/pic:") and len(keys[pic].rsplit(":", 1)[1]) == 16
    hidden = next(e for e in c.shadowed if e.archive == "data02020.arc")
    with pytest.raises(assets.AssetError, match="shadowed"):
        assets.KeyTable.build(c, {**keys, hidden: assets.source_key(hidden, digest[hidden], "0" * 16)})
    other = next(e for e in loaded if e.name == "other")
    with pytest.raises(assets.AssetError, match="names two entries"):
        assets.KeyTable.build(c, {**keys, other: keys[pic]})  # a duplicate key
    assert assets.entry_label(chr(0x7D75), "0123456789abcdef") == "x-0123456789abcdef"  # never a game word


def test_inventory_keys_loaded_entries_and_names_what_shadows_the_rest(tmp_path: Path) -> None:
    """INV-DATA-7 in the inventory: shadowing per group, a key on every loaded entry, none on a shadowed
    one, the shadowed copies with the content of the loaded one counted."""
    game = write_copy(tmp_path / "game")
    r = inventory.run_inventory(game, tmp_path / "out", KEY, deep_audio=False, full_movie=False, workers=2)
    t = r.totals
    assert (t.shadowed_entries, t.shadowed_same_content, t.names_in_several_groups) == (2, 1, 2)
    assert t.duplicate_names_inside_archives == {"data02998.arc": 1} and t.keys == t.entries - 2
    assert t.profile_key_check == KEY.check_value()
    doc: Any = r.doc
    by = {f"{e['archive']}#{e['index']}": e for e in doc["entries"]}
    assert by["data02020.arc#0"]["shadowed_by"] == "data02010.arc#0" and "key" not in by["data02020.arc#0"]
    assert by["data02010.arc#0"]["key"].startswith("src:data02010.arc/pic:")
    assert by["data04014.arc#0"]["group"] == "data04xxx.arc" and "shadowed_by" not in by["data05011.arc#0"]
    keys = [e["key"] for e in doc["entries"] if "key" in e]
    assert len(set(keys)) == len(keys)


def test_ui_indexes_loaded_pictures_and_checks_the_keys_it_is_given(tmp_path: Path) -> None:
    """INV-DATA-7 for the profile: ui.json names pictures by their keys' hashes (ruling LR-77); the hash of a key of a
    shadowed copy, or of no loaded entry, fails."""
    pics = ui.picture_index(write_copy(tmp_path / "game"), KEY, workers=2)
    pic = pics.get("pic")
    assert pic is not None and pic.entry.archive == "data02010.arc" and pics.get("mask") is not None
    assert {p.entry.ref for p in pics.by_name.values()} == {
        "data02010.arc#0",
        "data02010.arc#1",
        "data02998.arc#0",
        "pictures.arc#0",
    }
    assert ui.check_keys({"choices": [{"jp_key": key_hash(pic.key), "en_key": None}]}, pics, pics) == []
    hidden = next(e for e in pics.catalog.shadowed if e.archive == "data02020.arc")
    stale = assets.source_key(hidden, pic.sha256, "0" * 16)
    got = ui.check_keys({"pictures_not_identical": [{"jp_key": key_hash(stale)}]}, pics, pics)
    assert got == [f"ui.json: jp key hash {key_hash(stale)} names no entry the copy loads"]
    assert ui.check_keys({"en_only_pictures": ["0" * 16]}, pics, pics)  # no entry at all
