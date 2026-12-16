# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (a host run's lines written here, the scenario units of utsusemi.cli.hostrun).
"""tools/slice.py guide (`slicekit.guide`, ruling LR-106): the owner's guide facts for Check 3 from a host run of the
opening and the package's units: the times from New game of the unit entries, choices, luminance filter, effects, rule
and camera-moved transitions, the minified stretches, and the perf.txt counters with the stalls by class and site."""

from __future__ import annotations

from pathlib import Path

from utsusemi.cli import hostrun as hr
from utsusemi.cli import synthpkg
from utsusemi.gen import formats as gf
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import saves
from utsusemi.ir.clock import VBLANK_US
from utsusemi.psp import pack as pk
from utsusemi.psp import target as tg
from utsusemi.psp.package import font

from slicekit import guide as gd
from slicekit import package as pkg

S = 1_000_000  # us per second
U0, U1 = "00000000000000aa", "00000000000000bb"
UNITS = {0: U0, 1: U1}
LUMA, BLEND = int(g.Filter.LUMA), int(g.Filter.BLEND)
STAGED = int(g.CameraFlags.STAGED)
OPS: dict[tuple[int, int], g.Op] = {
    (0, 1): g.CameraOp(y=0, scale=65536, time=0, curve=0, flags=0),
    (0, 2): g.CameraOp(y=64, scale=65536, time=0, curve=0, flags=STAGED),  # a move at the commit after it
    (0, 4): g.CameraOp(y=64, scale=65536, time=0, curve=0, flags=STAGED),  # where the camera is: no move
    (0, 6): g.FilterOp(kind=LUMA, color=0, strength=255, time=0, curve=0),
    (0, 8): g.FilterOp(kind=BLEND, color=0, strength=255, time=0, curve=0),
    (1, 2): g.CameraOp(y=0, scale=131072, time=0, curve=0, flags=STAGED),  # applied by a COMMIT_NOW: not a transition
}


def op_at(u: int, w: int) -> g.Op:
    return OPS[(u, w)]


LINES = f"""op 0 0 SET 0 0
op 0 1 CAMERA {10 * S} {10 * S}
op 0 2 CAMERA {20 * S} {20 * S}
op 0 3 COMMIT_RULE {20 * S} {21 * S}
minified 1 {21 * S}
op 0 4 CAMERA {30 * S} {30 * S}
op 0 5 COMMIT_FADE {30 * S} {31 * S}
op 0 6 FILTER {40 * S} {40 * S}
op 0 7 FILTER_OFF {50 * S} {51 * S}
op 0 8 FILTER {55 * S} {55 * S}
minified 0 {60 * S}
op 0 9 CALL {60 * S} {60 * S}
stall 1 0 QUAKE block
counted 1 0 QUAKE
op 1 0 QUAKE {70 * S} {71 * S}
minified 2 {100 * S}
op 1 1 SHAKE {100 * S} {101 * S}
counted 1 1 SHAKE
op 1 2 CAMERA {200 * S} {200 * S}
op 1 3 COMMIT_NOW {200 * S} {200 * S}
minified 0 {130 * S}
stall 1 4 SE_PLAY other
counted 1 4 SE_PLAY
op 1 4 SE_PLAY {300 * S} {300 * S}
op 1 5 CHOICE {400 * S} {410 * S}
minified 1 {500 * S}
op 1 6 COMMIT_RULE {3600 * S + 10 * S} {3600 * S + 11 * S}
counters 3 0
""".splitlines()


def _steps() -> list[dict[str, object]]:
    """The timeline's steps of the run's ops: unit u's op at word w came from source offset 0x100 u + 16 w."""
    out: list[dict[str, object]] = []
    for x in LINES:
        f = x.split()
        if f[0] == "op":
            u, w = int(f[1]), int(f[2])
            out.append({"u": UNITS[u], "src": 0x100 * u + 16 * w, "op": f[3], "us": int(f[4]), "end": int(f[5])})
    return out


def _facts() -> dict[str, object]:
    run = gd.parse(LINES)
    where = gd.sites(run, _steps(), UNITS)
    return gd.facts(run, UNITS, op_at, lambda u, w: where.get((u, w), f"{UNITS[u]}:w{w}"))


def test_times_count_from_new_game_and_name_each_unit_entry_choice_filter_and_effect() -> None:
    """The session's first op (the VM's own ops aside) is New game: each unit's first entry, the choices, the luminance
    filter to its FILTER_OFF (another filter kind is not one), each effect's count and first time."""
    got = _facts()
    assert got["units"] == [{"unit": U0, "at": "0:00:00"}, {"unit": U1, "at": "0:01:00"}]
    assert got["choices"] == ["0:06:30"]
    assert got["luminance_filter"] == [{"on": "0:00:30", "off": "0:00:40"}]
    assert got["effects"] == {
        "QUAKE": {"count": 1, "first": "0:01:00"},
        "SHAKE": {"count": 1, "first": "0:01:30"},
        "SWAY": {"count": 0, "first": None},
    }
    assert got["rule_transitions"] == {
        "COMMIT_RULE": {"count": 2, "first": "0:00:10"},
        "BG_RULE": {"count": 0, "first": None},
    }


def test_a_transition_moves_the_camera_only_when_its_staged_camera_differs() -> None:
    """A staged CAMERA to another y or scale moves the camera at its transition (T-PIX's camera-moved transitions);
    one to where the camera is does not, and a COMMIT_NOW applies its staged camera without being a transition."""
    assert _facts()["camera_moved_transitions"] == {"count": 1, "first": ["0:00:10"]}


def test_minified_spans_less_than_a_minute_apart_join_and_the_longest_stretches_are_named() -> None:
    """The drawn frames' minified count steps at its lines: the time with one or more, its share of the session, and
    the stretches (spans under `GAP_US` apart joined) with the most of it, by time, each with its share."""
    m = _facts()["minified"]
    assert m == {
        "seconds": 3180,
        "share": round(3180 / 3601, 3),
        "stretches": [
            {"from": "0:00:11", "to": "0:02:00", "minified_s": 69, "share": 0.63},
            {"from": "0:08:10", "to": "1:00:01", "minified_s": 3111, "share": 1.0},
        ],
    }


def test_the_perf_counters_are_the_host_runs_with_the_stalls_by_class_and_site() -> None:
    """A counted frame after a `stall ... block` line is a unit block's wait (LR-102's class), after another stall line
    play's own (by what it waits for), after none a draw's missing picture; each class with its sites, by the
    timeline's source offsets; the frames the session takes on the vblank."""
    p = _facts()["perf"]
    assert p == {
        "frames": -(-3601 * S // VBLANK_US),
        "stalls": 3,
        "clip_misses": 0,
        "underruns": 0,
        "stall_classes": {
            "draw": {"count": 1, "sites": [f"{U1}:0x110"]},
            "play_other": {"count": 1, "sites": [f"{U1}:0x140"]},
            "unit_block": {"count": 1, "sites": [f"{U1}:0x100"]},
        },
    }


def test_a_site_past_a_divergence_is_the_ops_word() -> None:
    """The steps pair with the run's ops only while their names agree (T-HOSTRUN): past a difference an op's site is
    its unit and word."""
    run = gd.parse(LINES)
    steps = _steps()
    steps[3] = {**steps[3], "op": "WAIT"}  # the COMMIT_RULE at word 3 of unit 0
    where = gd.sites(run, steps, UNITS)
    assert (0, 2) in where and (0, 3) not in where and (1, 0) not in where


def test_each_units_code_is_read_from_the_script_pack(tmp_path: Path) -> None:
    """`codes`: each unit's code words by its index from the package's script pack (the directory's block ids), so an
    op's operands decode at the host run's word."""
    scene = hr.scene_scene()
    by_name = {u.name: u for u, _ in scene.units}
    added = saves.additions(by_name, saves.analyse(by_name, [scene.units[0][0].name]))
    units = tuple(pk.UnitIn(u, pages, synthpkg.seen_of(u), added[u.name]) for u, pages in scene.units)
    root = scene.units[0][0].name
    script = pk.Script(units, hr.curves(), ("character:a",), hr.AUTO, hr.SPEEDS, hr.SKIP_FRAMES, 1000, entry=root)
    pages = tuple(p for _, ps in scene.units for p in ps)
    package = pk.build(script, font(tg.verified_fonts(), pages or synthpkg._pages()), scene.assets)
    for name, data in package.stamped(bytes(range(16))).items():
        (tmp_path / name).write_bytes(data)
    root = ir.unit_block(scene.units[0][0].name)
    block = next(i for i, ident in package.identities.items() if ident == root)
    d = pkg.directory(tmp_path)
    index = d.blocks.index(block & ((1 << gf.KEY_ASSET_INDEX_BITS) - 1))
    first = g.decode(gd.codes(tmp_path)[index], 0)[0]
    assert first == g.CameraOp(y=0, scale=hr.ONE, time=0, curve=0, flags=0)
