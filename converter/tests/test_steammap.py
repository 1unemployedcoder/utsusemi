# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The owner's cameras carried from the HD mode's shots to the Steam mode's (`utsusemi.bgi.steammap`, ruling LR-336):
by site through the token streams aligned, then only where the shot shows the same content. Synthetic data only."""

from __future__ import annotations

import synthetic
from utsusemi.bgi import scenario, steammap

U = "00112233445566aa"


def test_a_shot_name_is_carried_through_the_offsets_and_keeps_its_ordinal() -> None:
    units = {U: {0x40: 0x30, 0x80: 0x64}}
    assert steammap.carry_name(f"{U}-40", units) == f"{U}-30"
    assert steammap.carry_name(f"{U}-80.2", units) == f"{U}-64.2", "an ordinal after the command is lost"
    assert steammap.carry_name(f"{U}-start", units) == f"{U}-start"
    assert steammap.carry_name(f"{U}-90", units) is None, "a site with no EN token is carried"


def test_a_camera_is_carried_only_to_a_shot_of_the_same_content() -> None:
    units = {U: {0x40: 0x30, 0x80: 0x64}}
    jp = {f"{U}-40": frozenset({"a@1"}), f"{U}-80": frozenset({"b@1"}), f"{U}-c0": frozenset({"c@1"})}
    en = {f"{U}-30": frozenset({"A@1"}), f"{U}-64": frozenset({"X@1"}), f"{U}-99": frozenset({"C@1"})}
    same = {"a@1": "A@1", "b@1": "B@1", "c@1": "C@1"}
    got = steammap.carry(jp, en, units, same.get)
    assert dict(got.taken) == {f"{U}-30": f"{U}-40", f"{U}-99": f"{U}-c0"}, "a camera went to a shot of other content"
    assert got.by_content == {f"{U}-99"}, "the shot with no site did not take its camera by content alone"
    assert dict(got.default) == {f"{U}-64": "content"}
    assert got.dropped == (f"{U}-80",)


def test_a_shot_whose_site_misses_takes_the_one_camera_of_its_units_shots_of_the_same_content() -> None:
    units = {U: {0x40: 0x30}}
    jp = {f"{U}-40": frozenset({"a@1"}), f"{U}-80": frozenset({"b@1"}), f"{U}-c0": frozenset({"b@1"})}
    en = {f"{U}-30": frozenset({"X@1"}), f"{U}-99": frozenset({"B@1"}), f"{U}-aa": frozenset()}
    same = {"a@1": "A@1", "b@1": "B@1"}
    one = steammap.carry(jp, en, units, same.get, {f"{U}-80": 5, f"{U}-c0": 5}.get)
    assert dict(one.taken) == {f"{U}-99": f"{U}-80"} and one.by_content == {f"{U}-99"}
    assert dict(one.default) == {f"{U}-30": "content", f"{U}-aa": "no_site"}, "an empty shot took a camera"
    two = steammap.carry(jp, en, units, same.get, {f"{U}-80": 5, f"{U}-c0": 6}.get)
    assert f"{U}-99" in two.default, "a shot took one of two different cameras of alike shots"


def test_the_offsets_match_the_tokens_both_builds_share() -> None:
    a = scenario.parse(synthetic.scenario_file([("one", 0), ("two", 0)], [], "vq_000001"))
    b = scenario.parse(synthetic.scenario_file([("uno", 0), ("dos", 0)], [], None))  # no voice: a shorter stream
    m = steammap.offsets(a, b)
    ta = [t for t in scenario.iter_tokens(a) if t.token == 0x140]
    tb = [t for t in scenario.iter_tokens(b) if t.token == 0x140]
    assert [m[t.offset] for t in ta] == [t.offset for t in tb], "the messages are not matched across the builds"
