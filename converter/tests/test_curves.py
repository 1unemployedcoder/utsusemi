# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Curve tables (utsusemi.ir.curves) and the game's curve shapes (utsusemi.bgi.curves, analysis note A-8):
each used table within A-8 section 3.3's error bound of its closed form, endpoints exact, keys stable and
distinct, other indices refused; the quantised pipeline of A-8 section 3.5 at its edges."""

from __future__ import annotations

import numpy as np
import pytest

from utsusemi.bgi import curves as bc
from utsusemi.common import fnv1a64
from utsusemi.ir import curves as ic

# A-8 section 3.3: the largest error of a table against its closed form, as the note states it (two
# significant digits; a value counts when it rounds to the stated one or below)
BOUNDS = {0: 7.6e-6, 1: 1.5e-5, 2: 1.1e-5, 4: 1.1e-5, 5: 1.1e-5, 14: 5.7e-5, 15: 5.7e-5}
USED = (0, 1, 2, 4, 5, 14, 15)
NP_SHAPES = {
    0: lambda u: u,
    1: lambda u: (1 - np.cos(np.pi * u)) / 2,
    2: lambda u: np.sin(np.pi * u / 2),
    4: lambda u: u**2,
    5: lambda u: 1 - (1 - u) ** 2,
    14: lambda u: u**6,
    15: lambda u: 1 - (1 - u) ** 6,
}


def _largest_error(t: ic.CurveTable, index: int) -> float:
    u = np.linspace(0.0, 1.0, 256 * 64 + 1)
    s = np.array(t.samples, dtype=np.float64) / ic.SAMPLE_MAX
    return float(np.max(np.abs(np.interp(u, np.linspace(0.0, 1.0, 257), s) - NP_SHAPES[index](u))))


@pytest.mark.parametrize("index", USED)
def test_table_within_the_notes_bound(index: int) -> None:
    t = bc.table(index)
    err = _largest_error(t, index)
    exponent = int(np.floor(np.log10(BOUNDS[index])))
    assert err < BOUNDS[index] + 0.5 * 10.0 ** (exponent - 1), (index, err)
    assert t.samples[0] == 0 and t.samples[-1] == ic.SAMPLE_MAX  # endpoints exact (A-8 section 3.2)
    assert abs(t.at(0.37) - NP_SHAPES[index](0.37)) <= BOUNDS[index] * 1.01


def test_keys_stable_and_distinct() -> None:
    keys = {i: bc.table(i).key for i in USED}
    assert len(set(keys.values())) == len(USED)
    assert keys[4] == fnv1a64(b"bgi:curve:4") == bc.curve_ref(4).key
    assert bc.index_of(bc.curve_ref(15)) == 15


@pytest.mark.parametrize("index", [3, 6, 13, 16, -1])
def test_other_indices_refused(index: int) -> None:
    with pytest.raises(bc.CurveIndexError, match="no site"):
        bc.table(index)


def test_table_refuses_a_wrong_format() -> None:
    with pytest.raises(ic.CurveError, match="samples"):
        ic.CurveTable("x", (0, 1))
    with pytest.raises(ic.CurveError, match="outside"):
        ic.CurveTable("x", tuple([70000] * 257))


def test_quantised_pipeline_edges() -> None:
    assert bc.progress(0, 300) == 0 and bc.progress(300, 300) == 1 << 24 and bc.progress(999, 300) == 1 << 24
    assert bc.progress(5, 0) == 1 << 24  # T = 0: the end state at once (A-8 section 3.2)
    for i in USED:
        assert bc.eased(i, 0) == 0
        assert bc.eased(i, 1 << 24) == 1 << 16  # f(1) = 1 in the quantised form too
    assert bc.integer_value(256, 0, 1 << 15) == 128 and bc.integer_value(0, -3, 1) == -1  # floor, negative delta
    assert bc.path_value(0, 1 << 16, 1 << 16) == 1 << 16 and bc.path_value(0, -100, 1 << 15) == -50
    assert bc.layer_scale(1 << 16, 1 << 17, 0) == 1 << 16 and bc.layer_scale(1 << 16, 1 << 17, 1 << 16) == 1 << 17
