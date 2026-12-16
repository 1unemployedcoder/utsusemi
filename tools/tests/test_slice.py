# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/slice.py's checks on synthetic data: the host run's output parsed and compared with the timeline's steps (an
equal trace, a time off, a name off), its captures against capture_bytes and its pages against their areas; the
pixel oracle's dump times from the points (a site's visits, a point no visit reaches); the comparator's PNG reader
on every row filter, its dump records as us_test_slice.h writes them, its masks and its exclusions by name."""

from __future__ import annotations

import json
import struct
import zlib
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from utsusemi import common
from utsusemi.gen import tests as gt
from utsusemi.ir.presents import ENDLESS

from slicekit import expect as ex
from slicekit import hostrun as hr
from slicekit import tpix

V = 16680  # a vblank (us): a dump's neighbours

UNITS = {3: "00000000000000aa", 4: "00000000000000bb"}


def steps() -> list[dict[str, object]]:
    return [
        {"u": "00000000000000aa", "src": 16, "op": "BG_SET", "us": 0, "end": 0},
        {"u": "00000000000000aa", "src": 16, "op": "COMMIT_FADE", "us": 0, "end": 500000},
        {"u": "00000000000000aa", "src": 32, "op": "CALL", "us": 500000, "end": 500000},
        {"u": "00000000000000bb", "src": 8, "op": "MSG", "us": 500000, "end": 900000},
        {"u": "00000000000000aa", "src": 16, "op": "BG_SET", "us": 900000, "end": 900000},
    ]


def output(ops: list[tuple[int, int, str, int, int]]) -> list[str]:
    return [f"op {u} {pc} {n} {s} {e}" for u, pc, n, s, e in ops]


OPS = [
    (3, 0, "BG_SET", 0, 0),
    (3, 4, "COMMIT_FADE", 0, 500000),
    (3, 9, "CALL", 500000, 500000),
    (4, 0, "MSG", 500000, 900000),
    (3, 12, "BG_SET", 900000, 900000),
]


def test_the_session_starts_at_the_packages_entry_which_must_be_the_new_game_roots() -> None:
    # ruling LR-134: the package names a new game's unit in its header; the slice runs from it, and a package whose
    # entry is not the front end's new-game root fails (the product's New game would start another session)
    from utsusemi.gen import formats as gf

    from slicekit.package import Directory

    header = gf.ScriptHeader(
        units=2,
        files=2,
        curves=0,
        characters=0,
        seen_bits=0,
        arena_floor=0,
        pool_floor_blocks=0,
        auto_table_offset=0,
        speed_table_offset=0,
        skip_frames_per_page=0,
        speeds=1,
        entry=1,
        extra_entry=gf.SCRIPT_HEADER_EXTRA_NONE,
        extra_flag=0,
    )
    d = Directory({common.fnv1a64(b"other"): 0, common.fnv1a64(b"root"): 1}, (64, 64), header)
    assert ex.entry_unit(d, "root") == 1
    with pytest.raises(ex.EntryError, match="entry is unit 1, its new-game root's is 0"):
        ex.entry_unit(d, "other")
    with pytest.raises(ex.EntryError, match="its new-game root's is None"):
        ex.entry_unit(d, "missing")


def test_an_equal_trace_compares_equal_and_vm_ops_are_stepped_over() -> None:
    run = hr.parse([*output(OPS), "counters 0 0", "hostrun: US_OK"])
    got = hr.compare(run.ops, steps(), UNITS)
    assert got["equal"] and got["compared"] == 4 and run.end == "US_OK" and run.stalls == 0


def test_a_time_off_is_counted_by_op_with_its_site() -> None:
    ops = list(OPS)
    ops[3] = (4, 0, "MSG", 500000, 916680)  # seeded: the message ends a frame late
    got = hr.compare(hr.parse(output(ops)).ops, steps(), UNITS)
    assert not got["equal"] and got["first_divergence"] is None
    assert got["time_differences"]["MSG"]["ops"] == 1 and got["time_differences"]["MSG"]["worst_us"] == 16680
    assert got["time_differences"]["MSG"]["first"]["site"] == "00000000000000bb:0x8"


def test_a_name_off_ends_the_comparison_at_its_index() -> None:
    ops = list(OPS)
    ops[1] = (3, 4, "COMMIT_RULE", 0, 500000)  # seeded: another op
    got = hr.compare(hr.parse(output(ops)).ops, steps(), UNITS)
    assert got["first_divergence"] == {
        "index": 1,
        "runtime": "COMMIT_RULE",
        "timeline": "COMMIT_FADE",
        "site": "00000000000000aa:0x10",
    }


def test_captures_are_counted_against_capture_bytes() -> None:
    big = hr.CAPTURE_BYTES - 100
    run = hr.parse(
        ["capture 1 100 2000 40 US_OK", "capture 0 100 24476 40 US_E_SAVE_FULL", f"capture 1 50 {big} 40 US_OK"]
    )
    got = hr.captures(run.captures)
    assert got["taken"] == 3 and got["kept"] == 2 and got["refused"] == {"US_E_SAVE_FULL": 1}
    assert got["largest_bytes"] == 24616 and got["over"] == 1


def test_pages_outside_their_area_are_counted_once() -> None:
    lines = ["page 3 7 0 40 0 0 0 0", "page 3 7 0 40 2 3 0 0", "page 4 1 1 90 0 0 0 0", "page 4 2 1 90 1 5 0 0"]
    got = hr.pages(hr.parse([*lines, "page 3 9 0 30 0 0 4 3", "page 3 9 0 30 0 0 1 2"]).pages, UNITS)
    assert got["msgs"] == 6 and got["pages"] == 4 and got["pages_outside"] == 2
    assert got["by_style"] == {"adv": 1, "nvl": 1} and got["most_px"] == 5
    assert got["plates_outside"] == 1 and got["plate_most_px"] == 3 and got["plate_first"] == ["00000000000000aa:9"]


def test_a_point_dumps_at_each_visit_of_its_site() -> None:
    pts = [ex.Point(2, "00000000000000aa", 16, 100, "mid:COMMIT_FADE"), ex.Point(3, "00000000000000cc", 4, 0, "end:X")]
    dumps, missed, _ = ex.schedule(steps(), pts)
    assert dumps == [(t + k * V, 2, v) for t, v in ((100000, 1), (1000000, 2)) for k in (-1, 0, 1)] and missed == 1


def test_the_dumps_run_on_our_runs_clock() -> None:
    late = list(OPS)
    late[3] = (4, 0, "MSG", 500000, 916680)  # our run: the message ends a frame late, so the next visit comes later
    late[4] = (3, 12, "BG_SET", 916680, 916680)
    pts = [ex.Point(2, "00000000000000aa", 16, 100, "mid:COMMIT_FADE"), ex.Point(5, "00000000000000bb", 8, 0, "page")]
    ours = ex.own_steps(steps(), [(3, 10, "JUMP", 0, 0), *late])  # the runtime's own VM op is stepped over
    assert [s["us"] for s in ours] == [0, 0, 500000, 500000, 916680]  # the CALL takes the next paired step's start
    dumps, missed, _ = ex.schedule(ours, pts)
    assert dumps[1::3] == [(100000, 2, 1), (500000, 5, 1), (1016680, 2, 2)] and missed == 0
    assert dumps[::3] == [(t - V, n, v) for t, n, v in dumps[1::3]]  # each with its neighbours, a frame either side
    late[3] = (4, 0, "PAGE", 500000, 916680)  # seeded: the names part, the pairing stops there
    assert len(ex.own_steps(steps(), late)) == 2


def paced() -> list[dict[str, object]]:
    """A 30 s track started at site 16, then two messages our EN pacing runs longer than the reference's JP pacing."""
    return [
        {"u": "00000000000000aa", "src": 16, "op": "OBJ_TRACK", "us": 0, "end": 0, "chg": [[0, 30_000_000]]},
        {"u": "00000000000000aa", "src": 32, "op": "MSG", "us": 1_000_000, "end": 5_000_000},
        {"u": "00000000000000aa", "src": 48, "op": "MSG", "us": 5_000_000, "end": 9_000_000},
    ]


A, B, C = ("00000000000000aa", 16), ("00000000000000aa", 32), ("00000000000000aa", 48)


def test_a_point_a_running_change_shows_is_dumped_at_the_references_time_since_its_start() -> None:
    page = [ex.Point(7, C[0], C[1], 600, "page:MSG")]
    ref = ex.Reference({7: (3000, 3600)}, {A: (0,), B: (1000,), C: (3000,)})  # the reference's messages: shorter
    dumps, _, counts = ex.schedule(paced(), page, ref)
    assert dumps[1] == (3_600_000, 7, 1) and counts == {"anchored": 1, "split": 0}
    assert ex.schedule(paced(), page)[0][1] == (5_600_000, 7, 1)  # seeded: no reference, the point's own site's start
    ended = paced()
    ended[0]["chg"] = [[0, 900_000]]  # a change that ended before the point: the point's own site anchors it
    assert ex.schedule(ended, page, ref)[0][1] == (5_600_000, 7, 1)


def test_running_changes_whose_anchors_part_are_counted_and_the_latest_started_one_anchors() -> None:
    page = [ex.Point(7, C[0], C[1], 600, "page:MSG")]
    two = paced()
    two[1] = {**two[1], "op": "OBJ_TWEEN", "end": 1_000_000, "chg": [[0, 20_000_000]], "src": 32}
    two.insert(2, {"u": B[0], "src": B[1], "op": "MSG", "us": 1_000_000, "end": 5_000_000})
    ref = ex.Reference({7: (3000, 3600)}, {A: (0,), B: (2000,), C: (3000,)})
    dumps, _, counts = ex.schedule(two, page, ref)
    assert dumps[1] == (2_600_000, 7, 1) and counts == {"anchored": 1, "split": 1}
    loop = paced()
    loop[0]["chg"] = [[0, ENDLESS]]  # a change an op ends: not followed, the point's own site anchors it
    assert ex.schedule(loop, page, ref)[0][1] == (5_600_000, 7, 1)


@pytest.mark.parametrize("op", ["OBJ_SET", "WINDOW_SHOW"])  # the scene band, or what T-PIX masks
def test_an_anchor_across_a_scene_change_keeps_the_points_own_time(op: str) -> None:
    end = [ex.Point(7, C[0], C[1], 600, "end:OBJ_SET")]
    ref = ex.Reference({7: (3000, 3600)}, {A: (0,), B: (1000,), C: (3000,)})
    shown = paced()
    shown[2] = {**shown[2], "op": op, "end": 5_000_000}  # the point's own op changes what T-PIX compares
    dumps, _, counts = ex.schedule(shown, end, ref)
    assert dumps[1] == (5_600_000, 7, 1) and counts == {"anchored": 0, "split": 1}
    assert ex.schedule(paced(), end, ref)[0][1] == (3_600_000, 7, 1)  # seeded: a message there, the anchor holds


def test_a_change_from_the_points_own_site_on_keeps_its_own_time() -> None:
    mid = [ex.Point(7, C[0], C[1], 600, "mid:COMMIT_FADE")]
    ref = ex.Reference({7: (5300, 5900)}, {A: (600,), B: (1600,), C: (5300,)})  # the track's anchor: 5.3 s on ours
    later = paced()
    later[2] = {**later[2], "op": "SE_STOP", "end": 5_000_000}
    later += [
        {"u": C[0], "src": None, "op": "CAMERA", "us": 5_100_000, "end": 5_100_000},  # the site's second visit after it
        {"u": C[0], "src": C[1], "op": "COMMIT_FADE", "us": 5_100_000, "end": 6_100_000, "chg": [[0, 1_000_000]]},
    ]
    dumps, _, counts = ex.schedule(later, mid, ref)
    assert dumps[1] == (5_600_000, 7, 1) and counts == {"anchored": 0, "split": 1}  # the track's phase parts
    later[-1]["chg"] = []  # seeded: the transition starts nothing, the track anchors the point inside its fade
    assert ex.schedule(later, mid, ref)[0][1] == (5_300_000, 7, 1)


def test_an_anchor_across_another_changes_end_keeps_the_points_own_time() -> None:
    end = [ex.Point(7, C[0], C[1], 600, "page:MSG")]
    ref = ex.Reference({7: (3000, 3600)}, {A: (0,), B: (1000,), C: (3000,)})
    fade = paced()
    fade[0] = {**fade[0], "chg": [[0, 4_000_000]]}  # site 16's change ends between the two times
    fade[1] = {**fade[1], "chg": [[0, 29_000_000]]}  # site 32's, the latest started, anchors the point at 3.6 s
    dumps, _, counts = ex.schedule(fade, end, ref)
    assert dumps[1] == (5_600_000, 7, 1) and counts == {"anchored": 0, "split": 1}
    fade[0]["chg"] = [[0, 3_500_000]]  # seeded: it ends before the anchor's time, the anchor holds
    assert ex.schedule(fade, end, ref)[0][1] == (3_600_000, 7, 1)


def test_a_step_keeps_the_changes_it_started_from_its_own_start() -> None:
    from utsusemi.ir.clock import Assets, Step
    from utsusemi.ir.presents import EVERY, Request

    st = Step("u", 0, 16, "OBJ_TRACK", 3, 3, Assets(), us=50_040, levels=(Request(EVERY, 66_720, 1_066_720),))
    assert ex.step_doc(st)["chg"] == [[16_680, 1_016_680]]
    endless = Step("u", 0, 16, "OBJ_SCROLL", 3, 3, Assets(), us=50_040, levels=(Request(EVERY, 50_040),))
    assert ex.step_doc(endless)["chg"] == [[0, ENDLESS]] and "chg" not in ex.step_doc(
        Step("u", 0, 16, "X", 0, 0, Assets())
    )


def test_the_eboot_run_is_compared_with_the_host_run_op_by_op() -> None:
    assert hr.same_run(OPS[:3], OPS) == {"compared": 3, "equal": True, "first_difference": None}
    off = list(OPS)
    off[2] = (3, 9, "CALL", 516680, 516680)  # seeded: the EBOOT's op a frame later than the host's
    got = hr.same_run(off, OPS)
    assert not got["equal"] and got["first_difference"]["index"] == 2


def test_a_picture_comes_from_the_copy_the_hints_table_names() -> None:
    from utsusemi.bgi import hints

    jp_key, en_key = "src:a.arc/p1:" + "0" * 16, "src:a.arc/p2:" + "1" * 16
    derived = f"half:1:{en_key}"  # a derived picture names its source key
    assets = [("bg", jp_key), ("bg", en_key), ("fx", derived), ("voice", "src:v.arc/x:" + "2" * 16)]
    inv = {("a.arc", "p1"): 24, ("a.arc", "p2"): 32}
    en_inv = {("a.arc", "p2"): 24}
    got = ex.sources(assets, inv, en_inv, {hints.key_hash(en_key): "en", hints.key_hash(jp_key): "jp"})
    by_key = {k: (en, alpha) for _, k, en, alpha in got}
    assert len(got) == 3  # pictures only
    assert by_key[common.fnv1a64(jp_key.encode())] == (False, False)  # the JP copy's 24-bit picture: no alpha
    assert by_key[common.fnv1a64(en_key.encode())] == (True, False)  # the EN copy's row, not the JP copy's 32 bits
    assert by_key[common.fnv1a64(derived.encode())][0]  # from the EN copy through its source key
    assert not any(en for _, _, en, _ in ex.sources(assets, inv, en_inv, {}))  # seeded: no hint, all the JP copy's


def test_each_smoke_run_boots_a_fresh_card(tmp_path: Path) -> None:
    import slice as sl

    psp = tmp_path / ".ppsspp" / "PSP"
    for p in ("SAVEDATA/USEM00001SYSA/DATA.BIN", "PPSSPP_STATE/s.ppst", "GAME/utsusemi_slice/old.usp"):
        (psp / p).parent.mkdir(parents=True, exist_ok=True)
        (psp / p).write_bytes(b"x")  # an earlier run's system record, save state and staged file
    game = sl.fresh_card(tmp_path)
    assert game == psp / "GAME" / "utsusemi_slice" and not any(game.iterdir())
    assert not (psp / "SAVEDATA").exists() and not (psp / "PPSSPP_STATE").exists()


def test_a_points_file_is_read_with_its_line_numbers(tmp_path: Path) -> None:
    f = tmp_path / "points.txt"
    f.write_text("# header\n00000000000000aa 0x10 1522 mid:COMMIT_RULE\n\n00000000000000bb 0x8 600 page:MSG\n")
    assert [(p.line, p.off, p.dt) for p in ex.read_points(f)] == [(2, 16, 1522), (4, 8, 600)]


# ---- the comparator --------------------------------------------------------------------------------------------------


def _filtered(rows: np.ndarray, bpp: int) -> bytes:
    """Rows encoded with the five row filters in turn (PNG's forward filters)."""
    out = bytearray()
    prev = np.zeros(rows.shape[1], np.int32)
    for y, row in enumerate(rows.astype(np.int32)):
        kind = y % 5
        left = np.concatenate([np.zeros(bpp, np.int32), row[:-bpp]])
        upleft = np.concatenate([np.zeros(bpp, np.int32), prev[:-bpp]])
        if kind == 0:
            f = row
        elif kind == 1:
            f = row - left
        elif kind == 2:
            f = row - prev
        elif kind == 3:
            f = row - (left + prev) // 2
        else:
            p = left + prev - upleft
            pa, pb, pc = abs(p - left), abs(p - prev), abs(p - upleft)
            f = row - np.where((pa <= pb) & (pa <= pc), left, np.where(pb <= pc, prev, upleft))
        out += bytes([kind]) + (f & 0xFF).astype(np.uint8).tobytes()
        prev = row
    return bytes(out)


def _png(rgb: np.ndarray) -> bytes:
    h, w, _ = rgb.shape

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    data = zlib.compress(_filtered(rgb.reshape(h, w * 3), 3))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", data) + chunk(b"IEND", b"")


def test_the_png_reader_undoes_every_row_filter(tmp_path: Path) -> None:
    rgb = (np.arange(10 * 9 * 3, dtype=np.uint32).reshape(10, 9, 3) * 2654435761 >> 13).astype(np.uint8)  # a hash
    (tmp_path / "a.png").write_bytes(_png(rgb))
    assert np.array_equal(tpix.read_png(tmp_path / "a.png"), rgb)


def record(line: int, rgb: np.ndarray | None, **head: Any) -> bytes:
    """A dump record as engine/tests/us_test_slice.h writes it."""
    pics = head.get("pictures", ())
    assert isinstance(pics, tuple)
    words = [
        line,
        head.get("t", 0) & 0xFFFFFFFF,
        head.get("t", 0) >> 32,
        5,
        0 if rgb is None else tpix.W * tpix.H * 4,
        head.get("y", 44 * 16) & 0xFFFFFFFF,
        head.get("scale", 1 << 16),
        head.get("window", 0),
        head.get("style", 0),
        head.get("level", 0),
        head.get("kind", 0),
        head.get("diffusion", 0),
        len(pics),
        head.get("motion", 0),
        len(head.get("densities", ())),
        *[w for k in (*head.get("densities", ()), 0, 0, 0, 0)[: tpix.MINIFIED] for w in (0, k)],
        head.get("change", 0),
        head.get("snap_y", head.get("y", 44 * 16)) & 0xFFFFFFFF,
        head.get("snap_scale", head.get("scale", 1 << 16)),
        head.get("snap_excluded", 0),
        *pics,
    ]
    out = b"USDP" + struct.pack(f"<{len(words)}I", *words)
    out += bytes(tpix.HEAD - len(out))
    if rgb is not None:
        out += np.concatenate([rgb, np.full((*rgb.shape[:2], 1), 255, np.uint8)], axis=2).tobytes()
    return out


def frames() -> tuple[np.ndarray, np.ndarray]:
    ref = (
        np.arange(tpix.CANVAS_H * tpix.W * 3, dtype=np.uint64).reshape(tpix.CANVAS_H, tpix.W, 3) * 2654435761 >> 13
    ).astype(np.uint8)
    return ref, ref[44 : 44 + tpix.H].copy()


def test_dump_records_are_read_by_offset(tmp_path: Path) -> None:
    _, ours = frames()
    f = tmp_path / "dumps.bin"
    f.write_bytes(
        record(9, None, t=1 << 33, y=-2 & 0xFFFFFFFF) + record(11, ours, window=255, style=256, pictures=(5,))
    )
    offs = tpix.dump_offsets(f)
    assert [x[0] for x in offs] == [9, 11]
    a, b = tpix.read_dump(f, offs[0][1]), tpix.read_dump(f, offs[1][1])
    assert a.scene_us == 1 << 33 and a.camera_y == -2 and a.rgb is None
    assert b.rgb is not None and np.array_equal(b.rgb, ours) and b.page and b.window == 255 and b.pictures == (5,)


def test_an_equal_frame_passes_and_an_off_one_fails(tmp_path: Path) -> None:
    ref, ours = frames()
    f = tmp_path / "d.bin"
    f.write_bytes(record(1, ours))
    v, _ = tpix.compare(tpix.read_dump(f, 0), ref, transition=False)
    assert v.passed and v.mean == 0
    worse = ours.copy()
    worse[:100] ^= 0x40  # seeded: a band off by 64
    f.write_bytes(record(1, worse))
    v, _ = tpix.compare(tpix.read_dump(f, 0), ref, transition=False)
    assert not v.passed and v.off > 0.3


def test_the_windows_are_masked_on_both_sides(tmp_path: Path) -> None:
    ref, ours = frames()
    ours[tpix.PORT_WINDOW_TOP :] = 0  # our window over the bottom rows: masked while a window shows
    f = tmp_path / "d.bin"
    f.write_bytes(record(1, ours, window=200))
    assert tpix.compare(tpix.read_dump(f, 0), ref, transition=False)[0].passed
    f.write_bytes(record(1, ours, window=0))  # seeded: no window shown, the same rows compared
    assert not tpix.compare(tpix.read_dump(f, 0), ref, transition=False)[0].passed


def test_the_reference_windows_reach_is_masked_under_a_low_camera(tmp_path: Path) -> None:
    ref, _ = frames()
    y = 88  # the camera low in the canvas: the original's window top lies above the port's on the screen
    ours = ref[y : y + tpix.H].copy()
    top = tpix.ORIGINAL_ADV_TOP * 3 // 8 - y  # the window's first downscaled row on the screen
    ours[top - tpix.REACH :] ^= 0x40  # the rows the downscale mixes with the window's differ
    f = tmp_path / "d.bin"
    f.write_bytes(record(1, ours, window=200, y=y * 16))
    assert tpix.compare(tpix.read_dump(f, 0), ref, transition=False)[0].passed
    ours[top - tpix.REACH - 1] ^= 0x40  # seeded: a row above the reach differs too
    f.write_bytes(record(1, ours, window=200, y=y * 16))
    assert tpix.compare(tpix.read_dump(f, 0), ref, transition=False)[0].mean > 0


def test_a_static_frame_that_drew_a_minified_layer_takes_its_classs_bound(tmp_path: Path) -> None:
    ref, ours = frames()
    near = ours.astype(np.int16)
    off = np.where(near < 128, 7, -7)  # each channel value off by exactly 7 where seeded
    near[: tpix.H // 2, :, 0] += off[: tpix.H // 2, :, 0]  # half the rows' red: a mean of 7/6 per channel value
    near[: tpix.H // 2, :, 1] += off[: tpix.H // 2, :, 1]  # and their green: 7/3, between the two bounds
    near = near.astype(np.uint8)
    f = tmp_path / "d.bin"
    f.write_bytes(record(1, near, densities=(87381,)))
    d = tpix.read_dump(f, 0)
    assert d.minified == 1 and d.densities == (87381,)
    v, _ = tpix.compare(d, ref, transition=False)
    assert gt.CHECK_T_PIX_STATIC_MEAN_MAX < v.mean <= gt.CHECK_T_PIX_MINIFIED_STATIC_MEAN_MAX
    assert v.passed and v.minified == 1
    f.write_bytes(record(1, near))  # seeded: no layer drawn minified, the static bound
    assert not tpix.compare(tpix.read_dump(f, 0), ref, transition=False)[0].passed


def test_a_mid_transition_frame_that_drew_a_minified_layer_takes_the_same_extension(tmp_path: Path) -> None:
    ref, ours = frames()
    near = ours.astype(np.int16)
    off = np.where(near < 128, 11, -11)  # each channel value off by 11 in half the rows: a mean of 11/2
    near[: tpix.H // 2] += off[: tpix.H // 2]
    f = tmp_path / "d.bin"
    f.write_bytes(record(1, near.astype(np.uint8), densities=(87381,)))
    v, _ = tpix.compare(tpix.read_dump(f, 0), ref, transition=True)
    assert gt.CHECK_T_PIX_TRANSITION_MEAN_MAX < v.mean <= gt.CHECK_T_PIX_MINIFIED_TRANSITION_MEAN_MAX and v.passed
    f.write_bytes(record(1, near.astype(np.uint8)))  # seeded: no layer drawn minified, the transition bound
    assert not tpix.compare(tpix.read_dump(f, 0), ref, transition=True)[0].passed


@pytest.mark.parametrize(("mid", "change", "passes"), [(True, 0, True), (False, 2, True), (False, 0, False)])
def test_a_mid_transition_frame_passes_within_a_frame_of_timing(
    tmp_path: Path, mid: bool, change: int, passes: bool
) -> None:
    (tmp_path / "ref.png").write_bytes(_png(np.full((960, 1280, 3), 77, np.uint8)))
    good = np.full((tpix.H, tpix.W, 3), 77, np.uint8)
    bad = good ^ 0x40  # a frame whose change is a frame ahead of the reference's
    f = tmp_path / "dumps.bin"
    f.write_bytes(record(4, good) + record(4, bad, change=change) + record(4, bad))
    at = [x[1] for x in tpix.dump_offsets(f)]
    job = tpix.Job(f, at[1], tmp_path / "ref.png", mid, tmp_path / "fail", frozenset(), frozenset(), (at[0], at[2]))
    v = tpix.judge(job)
    assert v.passed == passes and v.transition == (mid or bool(change))  # seeded: a static frame takes no neighbour


def test_a_frame_a_vblank_from_a_quake_is_excluded_with_it(tmp_path: Path) -> None:
    (tmp_path / "ref.png").write_bytes(_png(np.full((960, 1280, 3), 77, np.uint8)))
    bad = np.full((tpix.H, tpix.W, 3), 77 ^ 0x40, np.uint8)  # still shaken on the reference's clock
    f = tmp_path / "dumps.bin"
    f.write_bytes(record(4, bad, motion=1) + record(4, bad) + record(4, bad))
    at = [x[1] for x in tpix.dump_offsets(f)]
    job = tpix.Job(f, at[1], tmp_path / "ref.png", False, tmp_path / "fail", frozenset(), frozenset(), (at[0], at[2]))
    assert tpix.judge(job).cls == "quake"
    job = tpix.Job(f, at[1], tmp_path / "ref.png", False, tmp_path / "fail", frozenset(), frozenset(), (at[2],))
    assert tpix.judge(job).cls == "compared"  # seeded: no neighbour in the quake, the frame is compared (and fails)


def test_the_ge_minification_at_two_averages_each_texel_square_rounded_down() -> None:
    shape = (2 * tpix.CANVAS_H, 2 * tpix.W, 3)
    tex = (np.arange(np.prod(shape), dtype=np.uint64).reshape(shape) * 2654435761 >> 13).astype(np.uint8)  # a hash
    blocks = tex.astype(np.int64).reshape(tpix.CANVAS_H, 2, tpix.W, 2, 3).sum(axis=(1, 3)) // 4
    assert np.array_equal(tpix.ge_minified(tex, Fraction(2)), blocks.astype(np.uint8))


def test_the_variant_model_of_a_flat_reference_is_the_reference() -> None:
    src = np.full((960, 1280, 3), 77, np.uint8)
    d = tpix.Dump(1, 0, 0, 44 * 16, 1 << 16, 0, 0, False, 0, 0, 0, 0, (), None, 1, (87381,))
    assert tpix.minified_errors(d, src) == (0.0, 0.0)


@pytest.mark.parametrize(
    ("head", "why"),
    [
        ({"window": 255, "style": 256 | tpix.NVL}, "nvl-window"),
        ({"level": 128, "kind": tpix.LUMA}, "luminance-filter"),
        ({"diffusion": 3}, "diffusion"),
        ({"motion": 1}, "quake"),
        ({"motion": 2, "pictures": (8,)}, "shake"),
        ({"pictures": (7,)}, "en-picture"),
        ({"pictures": (8 | 1 << 31,)}, "mask-without-alpha"),
        ({"scale": 3 << 15}, "camera-scaled"),
        ({"change": 1, "snap_y": 12 * 16}, "camera-moved-transition"),
        ({"change": 1, "snap_scale": 3 << 15}, "camera-moved-transition"),
        ({"change": 3}, ""),
        ({"change": 1, "snap_excluded": 2}, "shake"),
        ({"change": 1, "snap_excluded": 4}, "luminance-filter"),
        ({"change": 2, "snap_excluded": 4}, ""),
        ({"change": 0, "snap_y": 12 * 16}, ""),
        ({"pictures": (8,), "level": 128, "kind": 1}, ""),
    ],
)
def test_frames_are_excluded_by_name(tmp_path: Path, head: dict[str, object], why: str) -> None:
    f = tmp_path / "d.bin"
    f.write_bytes(record(1, None, **head))
    assert tpix.exclusion(tpix.read_dump(f, 0), frozenset({7}), frozenset({8})) == why


def test_a_bounded_run_is_killed_at_its_bound_and_says_so(tmp_path: Path) -> None:
    """The fleets' host runs (`hostrun.bounded`): one that never ends is killed at its bound, which it reports."""
    import time

    with (tmp_path / "out.txt").open("w", encoding="utf-8") as f:
        t0 = time.monotonic()
        assert hr.bounded(["sleep", "60"], 1, f) == (-9, True)
        assert time.monotonic() - t0 < 10
        assert hr.bounded(["sh", "-c", "echo done"], 10, f) == (0, False)
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "done\n"


def test_red_slice_hw_classes_a_still_miss_as_the_window_judge_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Record 505 item 7 (ruling LR-317): `slice.py hw` sums the opening's frames as window.py's judge does, a missed
    frame whose screen did not move classed apart by the host run's model (ruling LR-296), its still word checked; the
    seed: it summed them without the host run, so the acceptance run reported no missed_still."""
    import slice as sl
    from slicekit import hw
    from slicekit import package as pkg

    v = 16683
    out, ch = tmp_path / "run", tmp_path / "ch"
    out.mkdir()
    steps = [{"u": "00000000000000aa", "src": 16, "op": "BG_SET", "us": 0, "end": 0}]
    (out / "steps.jsonl").write_text("".join(json.dumps(x) + "\n" for x in steps), encoding="utf-8")
    elapsed = {10: 2, 30: 2}  # two misses: row 10's frames lie in one picture's run, row 30's leave it
    rows, scene, at = [], 0, {}
    for n in range(40):
        scene += elapsed.get(n, 1) * v
        at[n] = scene
        e = elapsed.get(n, 1)
        rows.append(f"frame {n} {e} {scene} 0 0 0 0 0 0 1 0 100 5 0 100 " + " ".join(["0"] * 9))
    host = ["op 3 0 BG_SET 0 0", f"still {at[6]} {at[25]}", f"still {at[28]} {at[29]}", "stillcheck 5 0 2"]
    (out / "hostrun.txt").write_text("\n".join([*host, "hostrun: US_OK"]) + "\n", encoding="utf-8")
    (ch / "hwlink").mkdir(parents=True)
    tele = ["utsusemi-hwlink/2", "system 1 0", "op 3 0 BG_SET 0 0", *rows, "end 39"]
    (ch / hw.TELEMETRY).write_text("\n".join(tele) + "\n", encoding="utf-8")
    stub = pkg.Directory({0xAA: 3}, (0,) * 4, None)  # type: ignore[arg-type]
    monkeypatch.setattr(pkg, "directory", lambda _: stub)
    sl.main(["hw", "--package", str(tmp_path), "--out", str(out), "--channel", str(ch), "--json"])
    doc = json.loads((out / "hw.json").read_text(encoding="utf-8"))
    assert (doc["frames"].get("missed_still"), doc["frames"].get("missed_visible")) == (1, 1), "the host model's class"
    assert doc.get("stillcheck") == {"called_still": 5, "changed_within_horizon": 0, "still_runs": 2}


def test_red_the_judge_reads_stage_3s_closure_from_the_packages_acceptances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ruling LR-318: the judge reports Stage 3's criterion under the owner's decisions 2.1 and 3.1 directly: of the
    missed frames, those whose screen did not move (`missed_still`, counted first), those at a site the package's
    cost.json accepts (`accepted_by_owner`, `owner_pending`: `missed_accepted`) and the rest (`missed_unaccepted`, each
    by its frame and site), their sum the misses (the seed: the judge reported none of it)."""
    import slice as sl
    from slicekit import hw
    from slicekit import package as pkg

    v, aa = 16683, "00000000000000aa"
    out, ch, package = tmp_path / "run", tmp_path / "ch", tmp_path / "pkg"
    for d in (out, ch / "hwlink", package / "ir"):
        d.mkdir(parents=True)
    elapsed = {10: 2, 30: 2, 38: 2}  # still (row 10), at the accepted site (row 30), at the other site (row 38)
    rows, scene, at = [], 0, {}
    for n in range(45):
        scene += elapsed.get(n, 1) * v
        at[n] = scene
        rows.append(f"frame {n} {elapsed.get(n, 1)} {scene} 0 0 0 0 0 0 1 0 100 5 0 100 " + " ".join(["0"] * 9))
    steps = [{"u": aa, "src": 0x10, "op": "BG_SET", "us": 0, "end": 0},
             {"u": aa, "src": 0x20, "op": "OBJ_XFADE", "us": at[35], "end": at[44]}]  # fmt: skip
    (out / "steps.jsonl").write_text("".join(json.dumps(x) + "\n" for x in steps), encoding="utf-8")
    ops = ["op 3 0 BG_SET 0 0", f"op 3 1 OBJ_XFADE {at[35]} {at[44]}"]
    host = [*ops, f"still {at[6]} {at[25]}", f"still {at[28]} {at[29]}", "stillcheck 5 0 2", "hostrun: US_OK"]
    (out / "hostrun.txt").write_text("\n".join(host) + "\n", encoding="utf-8")
    tele = ["utsusemi-hwlink/2", "system 1 0", *ops, *rows, "end 44"]
    (ch / hw.TELEMETRY).write_text("\n".join(tele) + "\n", encoding="utf-8")
    site = {"file_hash": aa, "class": "plain", "model_ms": 9.0, "pairs": [], "blur": None}
    prices = {"format": "utsusemi-site-prices/1", "sites": [{**site, "src": "0x10"}, {**site, "src": "0x20"}]}
    (package / "ir" / "site_prices.json").write_text(json.dumps(prices), encoding="utf-8")
    accepted = [{"file_hash": aa, "src": "0x10", "cause": "layers", "ge_ms": 15.0, "what": ""}]
    (package / "ir" / "cost.json").write_text(json.dumps({"accepted_by_owner": accepted, "owner_pending": []}))
    stub = pkg.Directory({0xAA: 3}, (0,) * 4, None)  # type: ignore[arg-type]
    monkeypatch.setattr(pkg, "directory", lambda _: stub)
    sl.main(["hw", "--package", str(package), "--out", str(out), "--channel", str(ch), "--json"])
    f = json.loads((out / "hw.json").read_text(encoding="utf-8"))["frames"]
    got = [f.get(k) for k in ("missed", "missed_still", "missed_accepted", "missed_unaccepted")]
    assert got == [3, 1, 1, 1], "the closure's classes, their sum the misses"
    assert f.get("unaccepted") == [[38, f"{aa}:0x20"]], "the rest by frame and site"
