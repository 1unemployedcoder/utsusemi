# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The run judges' closure of Stage 3 (rulings LR-318, LR-319; `slicekit.hw.judged_frames`): a held or skip window's
misses with no source offsets are unattributed, never unaccepted, and the offsets a sourced run of the same code gives
put them at their sites."""

from __future__ import annotations

from slicekit import hostrun as hr
from slicekit import hw
from slicekit import windowcheck as wc


def test_red_a_held_runs_misses_without_offsets_are_unattributed_not_unaccepted() -> None:
    """Ruling LR-319: a held or skip window's steps carry no source offsets (built from its host run), so no frame of it
    is any site's; its misses are `missed_unattributed` (their own key), never unaccepted (the seed: they came out
    unaccepted at site None, a false signal against Stage 3's closure)."""
    v, aa = 16683, "00000000000000aa"
    elapsed = {30: 2, 38: 2}
    rows, scene, at = [], 0, {}
    for n in range(45):
        scene += elapsed.get(n, 1) * v
        at[n] = scene
        rows.append(f"frame {n} {elapsed.get(n, 1)} {scene} 0 0 0 0 0 0 1 0 100 5 0 100 " + " ".join(["0"] * 9))
    ops = ["op 3 0 BG_SET 0 0", f"op 3 1 OBJ_XFADE {at[35]} {at[44]}"]
    t = hw.parse(["utsusemi-hwlink/2", "system 1 0", *ops, *rows, "end 44"])
    bare = [{"u": aa, "src": None, "op": "BG_SET", "us": 0, "end": 0},
            {"u": aa, "src": None, "op": "OBJ_XFADE", "us": at[35], "end": at[44]}]  # fmt: skip
    host = hr.parse(ops).ops
    _, measured = wc.sites(t, wc.paired(t, bare, host), {3: aa}, {f"{aa}:0x10", f"{aa}:0x20"}, {})
    f = hw.judged_frames(t, None, (set(), wc.miss_sites(measured)))["frames"]
    assert (f.get("missed_unattributed"), f.get("missed_unaccepted")) == (2, 0), "no offset: no site, not unaccepted"
    # the offsets a sourced run of the same code gives by unit and word (`wc.with_offsets`'s filling): the misses' sites
    given, unknown = wc.filled(bare, host, {(3, 0): 0x10, (3, 1): 0x20})
    _, measured = wc.sites(t, wc.paired(t, given, host), {3: aa}, {f"{aa}:0x10", f"{aa}:0x20"}, {})
    f = hw.judged_frames(t, None, ({f"{aa}:0x10"}, wc.miss_sites(measured)))["frames"]
    assert unknown == 0 and (f["missed_accepted"], f["missed_unaccepted"], f["missed_unattributed"]) == (1, 1, 0)
    assert f["unaccepted"] == [[38, f"{aa}:0x20"]]
