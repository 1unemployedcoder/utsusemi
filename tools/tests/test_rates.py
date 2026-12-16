# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/rates.py (rulings LR-162, LR-178, LR-191): the GE rates from Check 3 item 12's pairs of cases, each the median
of the pair's differences within a round beside the load, with its 95% interval (written by the PSP); a rate
identified when its interval is narrow (a tenth of it, or 20 us), free when a narrow interval holds zero or when, wide
beside the load, its quiet interval holds zero within 20 us; refused when wide or wholly below zero; the runtime's own
draw per pixel, the tile's border and minification per texel (a run before LR-191: not measured); the noise of each
case split into the measurement point, the load and the GE's own; a missing key named."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rates

PX = 130560
REP = 3
# a PSP whose frame costs 300 us, a pixel 10 ns, a bind 40 us, bilinear 4 ns, blending 3 ns, the cut 5 ns, a sprite 900
# ns, a palette load 2 us, a copy 11 ns, the T8 texel 6 ns, the tiles' pixel 14 ns, their border 1.5 ns, a texel more
# under minification 8 ns; VRAM 2 ns below RAM. Each case: (px, sprites, binds, texels)
CASES = {
    "empty": (0, 0, 0, 0),
    "clear": (8 * PX, 0, 0, 0),
    "big": (REP * PX, REP * 15, REP, REP * PX),
    "big_half": (REP * PX // 2, REP * 15, REP, REP * PX // 2),
    "tiles": (REP * PX, REP * 48, REP * 12, REP * PX),
    "tiles_al": (REP * PX, REP * 48, REP * 12, REP * PX),
    "rebind": (REP * PX, REP * 48, REP * 48, REP * PX),
    "tiles_lin": (REP * PX, REP * 48, REP * 12, REP * PX),
    "tiles_min": (REP * PX, REP * 80, REP * 40, 4 * REP * PX),
    "tiles_blend": (REP * PX, REP * 48, REP * 12, REP * PX),
    "cut": (REP * PX, REP * 48, REP * 12, REP * PX),
    "thin": (REP * PX, REP * 1088, REP * 12, REP * PX),
    "cluts": (0, 0, 0, 0),
    "t8": (REP * PX, REP * 4, REP * 4, REP * PX),
    "copy": (REP * PX, 0, 0, 0),
    "vram": (REP * PX, REP * 15, REP, REP * PX),
}
# each pair: its cases and its true difference in us
PAIRS = {
    "clear": ("clear", "empty", 8 * PX * 0.5 / 1000),
    "px": ("big", "big_half", REP * PX // 2 * 10 / 1000),
    "tile": ("tiles", "empty", REP * PX * 14 / 1000),
    "align": ("tiles", "tiles_al", REP * PX * 1.5 / 1000),
    "minify": ("tiles_min", "tiles", REP * 28 * 40 + 3 * REP * PX * 8 / 1000),
    "bind": ("rebind", "tiles", REP * 36 * 40),
    "linear": ("tiles_lin", "tiles", REP * PX * 4 / 1000),
    "blend": ("tiles_blend", "tiles", REP * PX * 3 / 1000),
    "cut": ("cut", "tiles", REP * PX * 5 / 1000),
    "sprite": ("thin", "tiles", REP * 1040 * 0.9),
    "clut": ("cluts", "empty", 1024 * 2),
    "copy": ("copy", "empty", REP * PX * 11 / 1000),
    "vram": ("vram", "big", -REP * PX * 2 / 1000),
    "t8": ("t8", "empty", REP * 4 * 40 + REP * 2 + REP * PX * 6 / 1000),
}
NAME = "check3_20261210_120000"


def result_file(tmp_path: Path, pairs: dict[str, tuple[str, str, float]], half: dict[str, float] | None = None,
                spread: dict[tuple[str, str], int] | None = None,
                quiet: dict[str, tuple[float, float, float]] | None = None,
                first: float | None = 0.0) -> Path:  # fmt: skip
    """A result file of item 12: `half` widens a pair's interval beside the load (us either side), `quiet` sets a
    pair's quiet interval (median, lo, hi), `spread` sets every case's p99 - p50 per (condition, clock), `first` what
    drawing a frame first in its pair added (None: a run before ruling LR-191, which wrote none)."""
    half = half or {}
    spread = spread or {}
    quiet = quiet or {}
    lines = [
        "c3.format=utsusemi-check3/1",
        "c3.item12.clock=ge",
        "c3.item12.rounds.load=240",
        "c3.item12.rounds.quiet=120",
    ]
    lines += ["c3.item12.cluts.loads=1024", f"c3.item12.t8.palettes={REP}", "c3.item12.ge_misses=0"]
    for case, (px, sprites, binds, texels) in CASES.items():
        lines += [f"c3.item12.{case}.px={px}", f"c3.item12.{case}.sprites={sprites}", f"c3.item12.{case}.binds={binds}"]
        lines += [f"c3.item12.{case}.texels={texels}"]
        for cond in ("quiet", "load"):
            for clock in ("ge_us", "cpu_us"):
                p50 = 300 if case == "empty" else 3000
                key = f"c3.item12.{cond}.{case}.{clock}"
                wide = spread.get((cond, clock), 4)
                lines += [f"{key}.n=240", f"{key}.min={p50 - 2}", f"{key}.p50={p50}", f"{key}.p99={p50 + wide}"]
                lines += [f"{key}.max={p50 + wide + 1}"]
    for name, (a, b, d) in pairs.items():
        for cond in ("quiet", "load"):
            key = f"c3.item12.d.{cond}.{name}"
            h = half.get(name, 2.0) if cond == "load" else 2.0
            m, lo, hi = quiet[name] if cond == "quiet" and name in quiet else (d, d - h, d + h)
            lines += [f"{key}.cases={a}-{b}", f"{key}.n=240", f"{key}.median={round(m)}"]
            lines += [f"{key}.lo={round(lo)}", f"{key}.hi={round(hi)}"]
            lines += [] if first is None else [f"{key}.first_us={round(first)}"]
    p = tmp_path / f"{NAME}.txt"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def by_name(path: Path) -> dict[str, rates.Rate]:
    return {x.name: x for x in rates.rates(rates.read(path))}


def test_each_rate_is_its_pairs_median_difference_over_its_divisor(tmp_path: Path) -> None:
    rs = by_name(result_file(tmp_path, PAIRS))
    assert all(x.identified for x in rs.values()), [(x.name, x.why) for x in rs.values() if not x.identified]
    got = {k: round(v.value, 1) for k, v in rs.items()}
    assert got == {"frame_us": 300.0, "clear_ns_px": 0.5, "big_ns_px": 10.0, "tile_ns_px": 14.0, "align_ns_px": 1.5,
                   "bind_us": 40.0, "linear_ns_px": 4.0, "blend_ns_px": 3.0, "cut_ns_px": 5.0, "sprite_ns": 900.0,
                   "clut_us": 2.0, "copy_ns_px": 11.0, "vram_ns_px": -2.0, "t8_ns_px": 6.0,
                   "minify_ns": 8.0}  # fmt: skip
    assert rs["bind_us"].lo == pytest.approx(4318 / 108, abs=0.001) and rs["bind_us"].hi == pytest.approx(
        4322 / 108, abs=0.001
    )
    text = rates.toml(list(rs.values()), NAME)
    assert 'path = "rates.bind_us"' in text and f"r:{NAME}:c3.item12.d.load.bind.median" in text
    assert f"r:{NAME}:c3.item12.load.empty.ge_us.p50" in text


def test_a_wide_interval_or_one_below_zero_is_refused_and_a_narrow_one_holding_zero_is_free(tmp_path: Path) -> None:
    """The seeds: a bind whose interval is wider than a tenth of it, a blend that costs nothing within 20 us, a cut
    wholly below zero."""
    seeded = {**PAIRS, "blend": ("tiles_blend", "tiles", 3.0), "cut": ("cut", "tiles", -400.0)}
    rs = by_name(result_file(tmp_path, seeded, half={"bind": 900.0, "blend": 15.0}))
    assert not rs["bind_us"].identified and "interval" in rs["bind_us"].why
    assert not rs["t8_ns_px"].identified, "a rate built on a refused one is refused"
    assert rs["blend_ns_px"].identified and "free" in rs["blend_ns_px"].why
    assert not rs["cut_ns_px"].identified and "below zero" in rs["cut_ns_px"].why
    assert rs["big_ns_px"].identified and rs["vram_ns_px"].identified  # signed: below zero is its answer
    assert rates.main([str(result_file(tmp_path, seeded, half={"bind": 900.0}))]) == 1


def test_a_free_coefficient_wide_beside_the_load_is_identified_by_its_quiet_interval(tmp_path: Path) -> None:
    """Ruling LR-191: blending costs nothing while the GE waits on texels from RAM; beside the load its interval is
    wide ([-60, 50] us), with none it holds zero within 20 us: free. One whose quiet interval lies outside that, or
    whose load interval misses zero, stays refused (the seeds)."""
    seeded = {**PAIRS, "blend": ("tiles_blend", "tiles", -5.0), "cut": ("cut", "tiles", 0.0)}
    quiet = {"blend": (-1.0, -5.0, 4.0), "cut": (-25.0, -31.0, -18.0), "linear": (1.0, -3.0, 5.0)}
    rs = by_name(result_file(tmp_path, seeded, half={"blend": 55.0, "cut": 60.0, "linear": 400.0}, quiet=quiet))
    assert rs["blend_ns_px"].identified and "with no load" in rs["blend_ns_px"].why, rs["blend_ns_px"].why
    assert not rs["cut_ns_px"].identified and "wider" in rs["cut_ns_px"].why, "a quiet interval below zero: refused"
    assert not rs["linear_ns_px"].identified, "a load interval that misses zero: refused, however quiet"
    assert "# rates.blend_ns_px: free" in rates.toml(list(rs.values()), NAME), "a free rate: no derive, a comment"


def test_the_runtimes_draw_its_border_and_minification_and_a_run_before_them(tmp_path: Path) -> None:
    """Ruling LR-191: the tile rate (tiles less the empty frame per pixel), the border (tiles less the strips cut at
    the swizzled blocks' edges), minification per texel more than the pixels it fills less its binds more; each pair's
    order effect reported; a run before the redesign wrote none of the three nor an order effect: not measured."""
    rs = by_name(result_file(tmp_path, PAIRS, first=7.0))
    got = tuple(round(rs[n].value, 2) for n in ("tile_ns_px", "align_ns_px", "minify_ns"))
    assert got == (14.0, 1.5, 8.0), "cost: the tile rate, its border, a texel more under minification"
    assert rs["blend_ns_px"].first_us == 7.0, "cost: what drawing first added, per pair"
    text = rates.toml(list(rs.values()), NAME)
    assert f"r:{NAME}:c3.item12.tiles_min.texels" in text and 'path = "rates.minify_ns"' in text
    old = {k: v for k, v in PAIRS.items() if k not in ("tile", "align", "minify")}
    rs = by_name(result_file(tmp_path, old, first=None))
    assert [x.name for x in rs.values() if not x.identified] == ["tile_ns_px", "align_ns_px", "minify_ns"]
    assert all("not measured" in rs[n].why for n in ("tile_ns_px", "align_ns_px", "minify_ns"))
    assert rs["blend_ns_px"].first_us is None


def test_the_noise_splits_into_the_measurement_point_the_load_and_the_ges_own(tmp_path: Path) -> None:
    spread = {("load", "cpu_us"): 470, ("load", "ge_us"): 60, ("quiet", "cpu_us"): 400, ("quiet", "ge_us"): 10}
    n = rates.noise(rates.read(result_file(tmp_path, PAIRS, spread=spread)))
    assert n == {"load_cpu_us": 470, "load_ge_us": 60, "quiet_cpu_us": 400, "quiet_ge_us": 10,
                 "measurement_point_us": 410, "load_us": 50, "ge_own_us": 10}  # fmt: skip


def test_a_missing_key_is_named(tmp_path: Path) -> None:
    partial = {k: v for k, v in PAIRS.items() if k != "sprite"}
    with pytest.raises(rates.RatesError, match=r"c3\.item12\.d\.load\.sprite"):
        rates.rates(rates.read(result_file(tmp_path, partial)))
    assert rates.main([str(result_file(tmp_path, partial))]) == 3
    assert rates.main([str(tmp_path / "none.txt")]) == 3
    assert rates.main(["--bogus"]) == 2
