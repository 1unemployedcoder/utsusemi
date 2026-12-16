# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The unit table of D-FACT-1 (tools/lintkit/units.py; brief K4): the unit of a cited value from its
key, and whether a prose number shows that value in its own unit at its precision."""

from __future__ import annotations

import pytest

from lintkit import units


@pytest.mark.parametrize(
    ("key", "dim"),
    [
        ("runtime.io.params.chunk_bytes", "B"),
        ("b4.333.composite.us.p99", "s"),
        ("ms.333.rand.sync.lat_us.p50", "s"),
        ("meta.frame_phase[2].cpu_ms_skip_mode", "s"),
        ("converter.ir.params.preload_mib_s", "B/s"),
        ("b1.333.sas.8888.ram.swz.w32.x1.bl1.ns_px", "s"),
        ("audio.mix.r.333.load_permille", "ratio"),
        ("check.T-HW-PERF.stack_free_min_pct", "ratio"),
        ("runtime.save.params.autosave_interval_min", "s"),
        ("voice.rate.min", None),
        ("runtime.audio.params.clip_min_block_bytes", "B"),
        ("check.T-GE-PARITY.matching_count", None),
        ("c3.item2.c.ns_px_milli", "s"),  # the Check 3 program's thousandths
        ("c3.item8.random.milli_mib_s", "B/s"),
    ],
)
def test_the_unit_of_a_key(key: str, dim: str | None) -> None:
    got = units.key_unit(key)
    assert (got[0] if got else None) == dim


@pytest.mark.parametrize(
    ("number", "unit", "value", "key", "approx", "ok"),
    [
        ("64", "KiB", "65536", "runtime.io.params.chunk_bytes", False, True),
        ("64", "KiB", "131072", "runtime.io.params.chunk_bytes", False, False),
        ("64", "KiB", "65536", "meta.block", False, True),  # a key without a unit holds bytes
        ("4", "GiB", "4294967295", "meta.fat32_max_file", False, True),
        ("5", "%", "51", "audio.mix.r.333.load_permille", False, True),
        ("44.1", "kHz", "44100", "meta.pcm_rate_hz", False, True),
        ("0.813", "ms", "813", "b3.333.d.strip64.us.p99", False, True),
        ("21", "minutes", "1264.9", "jp.movies_total_s", False, True),
        ("127 000", None, "126692", "en.largest_unit_glyphs", True, True),
        ("127 000", None, "126692", "en.largest_unit_glyphs", False, False),
        ("60", None, "64", "check.T-GE-PARITY.matching_count", False, False),
        ("16", "KiB", "16384", "x_ms", False, False),  # other dimensions never match
        ("49.492", "ns", "49492", "c3.item2.c.ns_px_milli", False, True),  # thousandths of a ns
        ("49492", "ns", "49492", "c3.item2.c.ns_px_milli", False, False),
        ("9.677", "MiB/s", "9677", "c3.item8.random.milli_mib_s", False, True),
    ],
)
def test_a_prose_number_shows_its_value(
    number: str, unit: str | None, value: str, key: str, approx: bool, ok: bool
) -> None:
    assert units.shows(number, unit, value, key, approx) is ok


def test_a_value_is_rendered_in_the_prose_unit() -> None:
    assert units.render(131072, "runtime.io.params.chunk_bytes", "KiB", 0) == "128"
    assert units.render(11.6, "runtime.audio.params.grain_ms", "ms", 1) == "11.6"
    assert units.render(2097152, "meta.total_bytes", None, 0) == "2 097 152"
