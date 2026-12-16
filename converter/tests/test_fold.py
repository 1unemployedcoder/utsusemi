# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The trace's folding (utsusemi.bgi.fold, the reference of patch 0003's trace writer, provenance.md PF-7)
on synthetic sequences: lossless but for the clock of the repeats, nothing that does not repeat dropped,
polling patterns of several primitives reduced to one entry each, and the engine's output checked against it."""

import random
import zlib
from typing import Any

from utsusemi.bgi import fold
from utsusemi.bgi.fold import Prim
from utsusemi.common import JsonValue, jsonout


def prim(n: str, *a: Any, r: Any = None, t: int = 0, f: int = 0, pc: str = "x._bp") -> Prim:
    p: Prim = {"pc": pc, "op": "90:" + format(zlib.crc32(n.encode()) % 256, "02x"), "n": n, "a": list(a)}
    if r is not None:
        p["r"] = r
    p["t"], p["f"] = t, f
    return p


def clocked(seq: list[Prim], start: int = 1000, every: int = 2) -> list[Prim]:
    """The same primitives with a clock that moves on each one."""
    return [dict(p, t=start + i * every, f=(start + i * every) // 16) for i, p in enumerate(seq)]


def no_clock(seq: list[Prim]) -> list[Prim]:
    return [fold.strip_clock(p) for p in seq]


def test_a_run_of_the_same_primitive() -> None:
    seq = clocked([prim("gfx0.bmp_free", 129, r=0)] * 1027)
    out = fold.fold(seq)
    assert len(out) == 1 and out[0]["x"] == 1027 and "da" not in out[0]
    assert (out[0]["t"], out[0]["t1"]) == (seq[0]["t"], seq[-1]["t"])  # first and last clock kept
    assert fold.expand(out) == no_clock(seq)


def test_a_run_that_steps() -> None:
    seq = clocked([prim("sys.thread_post_n", 6, 2, 134220688 + 4 * i) for i in range(32)])
    out = fold.fold(seq)
    assert len(out) == 1 and out[0]["x"] == 32 and out[0]["da"] == [0, 0, 4]
    assert fold.expand(out) == no_clock(seq)


def test_two_entries_do_not_take_a_step() -> None:
    seq = clocked([prim("gfx0.obj_set_fade", 1, 6), prim("gfx0.obj_set_fade", 1, 27)])
    assert fold.fold(seq) == seq


def test_a_polling_loop_of_two_primitives_is_one_cycle() -> None:
    # a choice waiting: pop an event, read the cursor - every pass the same
    loop = [prim("gfx0.sub_obj_pop_event", 134235628, 8, r=1), prim("gfx0.sub_obj_get_cursor", 134235640, 8, r=1)]
    before = [prim("gfx1.spr_panel_create", -1342177278, r=8), prim("gfx1.spr_panel_start", 8, 134235540, r=0)]
    after = [prim("gfx0.sub_obj_delete", 8)]
    seq = clocked(before + loop * 5000 + after)
    out = fold.fold(seq)
    assert [("cyc" in o) for o in out] == [False, False, True, False]
    cyc = out[2]
    assert cyc["x"] == 5000 and no_clock(jsonout.objs(cyc["cyc"])) == no_clock(loop)
    assert (cyc["t"], cyc["t1"]) == (seq[2]["t"], seq[-2]["t"])
    assert fold.expand(out) == no_clock(seq) and fold.primitives(out) == len(seq)


def test_an_idle_thread_polling_four_primitives_with_one_offs_between() -> None:
    poll = [
        prim("gfx0.sub_obj_pop_event", 134219412, 8, r=1),
        prim("sys.count_keys", 2, r=0),
        prim("sys.count_keys", 4160, r=0),
        prim("sys.count_keys", 512, r=0),
    ]
    s1, s2, s3 = prim("gfx0.obj_set_offset", 1, 3, 4), prim("snd.se_play", 16, 128, 64, r=9), prim("gfx0.present", 0)
    seq = clocked([s1] + poll * 100 + [s2] + poll * 3 + [s3])
    out = fold.fold(seq)
    plain = [no_clock([o])[0] for o in out if "cyc" not in o]
    assert no_clock([s1, s2, s3]) == plain  # every primitive that does not repeat is there
    assert [o["x"] for o in out if "cyc" in o] == [100, 3]
    assert len(out) == 5 and fold.expand(out) == no_clock(seq)


def test_a_cycle_of_a_run_and_a_primitive() -> None:
    # X X Y X X Y ...: step 1 makes (X x2) Y, step 2 the cycle of the two
    x, y = prim("sys.thread_recv", 1, r=0), prim("gfx0.present", 0)
    seq = clocked([x, x, y] * 50)
    out = fold.fold(seq)
    assert len(out) == 1 and out[0]["x"] == 50 and jsonout.objs(out[0]["cyc"])[0]["x"] == 2
    assert fold.expand(out) == no_clock(seq)


def test_a_cycle_broken_in_its_middle_starts_over() -> None:
    a, b, c = prim("a.a", 1), prim("b.b", 2), prim("c.c", 3)
    seq = clocked([a, b, a, b, a, c])
    out = fold.fold(seq)
    assert out[0]["x"] == 2 and no_clock(jsonout.objs(out[0]["cyc"])) == no_clock([a, b])
    assert no_clock(out[1:]) == no_clock([a, c])
    assert fold.expand(out) == no_clock(seq)


def test_irregular_arguments_are_all_kept() -> None:
    # a fade by uneven steps: nothing repeats, nothing is folded
    seq = clocked(
        [
            p
            for v in (6, 27, 55, 83, 110, 138, 172, 200, 228, 256)
            for p in (prim("gfx0.obj_set_fade", -251658240, v), prim("gfx0.present", 0))
        ]
    )
    out = fold.fold(seq)
    assert out == seq


def test_strings_fold_only_when_the_same() -> None:
    s = {"v": 70, "s": "pictures.arc"}
    seq = clocked([prim("sys.file_exists", s, {"v": 71 + i, "s": f"pic{i}"}, r=1) for i in range(3)])
    assert fold.fold(seq) == seq
    same = clocked([prim("sys.file_exists", s, {"v": 71, "s": "pic"}, r=1)] * 3)
    assert fold.fold(same)[0]["x"] == 3


def test_unfolded_is_every_primitive_as_it_ran() -> None:
    seq = clocked([prim("gfx0.present", 0)] * 4)
    assert fold.fold(seq, on=False) == seq


def test_lossless_on_random_sequences() -> None:
    rng = random.Random(20261128)
    alphabet = [prim("p.a", 1), prim("p.b", 2, r=0), prim("p.c", 3), prim("p.d", 4, r=1), prim("p.a", 2)]
    for _ in range(400):
        n = rng.randrange(0, 120)
        seq: list[Prim] = []
        while len(seq) < n:  # pieces that repeat, and pieces that do not
            piece = [rng.choice(alphabet) for _ in range(rng.randrange(1, 6))]
            seq += piece * rng.randrange(1, 5)
        seq = clocked(seq)
        out = fold.fold(seq)
        assert fold.expand(out) == no_clock(seq)
        assert fold.primitives(out) == len(seq)
        assert len(out) <= len(seq)


def test_long_polling_folds_to_a_constant_size() -> None:
    poll = [
        prim("sys.msgq_get", 134217728, r=0),
        prim("sys.thread_recv", 134217752, r=0),
        prim("gfx0.sub_obj_pop_event", 134219412, 8, r=1),
    ]
    for reps in (10, 1000, 100000):
        out = fold.fold(clocked(poll * reps, every=1))
        assert len(out) == 1 and out[0]["x"] == reps


def test_check_fold_compares_the_engine_with_the_reference() -> None:
    ops = clocked([prim("gfx0.sub_obj_pop_event", 1, 8, r=1), prim("gfx0.sub_obj_get_cursor", 2, 8, r=1)] * 20)
    bg = clocked([prim("sys.thread_recv", 7, r=0)] * 30 + [prim("gfx0.present", 0)], start=5000)
    raw: list[Prim] = [{"ev": "cmd", "seq": 1, "name": "choice", "ops": list[JsonValue](ops)}]
    raw += [dict(p, ev="op", tid=15, during=1) for p in bg]
    good: list[Prim] = [{"ev": "cmd", "seq": 1, "name": "choice", "ops": list[JsonValue](fold.fold(ops))}]
    for it in fold.fold(bg):
        good.append(dict(it, ev="op", tid=15, during=1))
    r = fold.check_fold(raw, good)
    assert r["equal"] and r["commands"] == 1 and r["other_thread_lines"] == {"unfolded": 31, "folded": 2}
    good_ops = jsonout.objs(good[0]["ops"])
    bad: list[Prim] = [dict(good[0], ops=[*good_ops[:-1], dict(good_ops[-1], x=19)]), *good[1:]]
    r = fold.check_fold(raw, bad)
    assert not r["equal"] and "seq 1" in jsonout.text(jsonout.items(r["differences"])[0])
