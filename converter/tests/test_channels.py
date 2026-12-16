# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The channel measurement (utsusemi.bgi.channels): two channels are equal when no sample differs or the side signal
lies at least `converter.psp.params.mono_side_db_max` dB below the mid signal (the spec's value, not a constant of the
code: reconciliation.md R-10); one channel is equal by itself."""

from __future__ import annotations

import numpy as np

from utsusemi.bgi import channels
from utsusemi.gen import params as gp


def _stereo(d: int) -> np.ndarray:
    """1000 samples of a constant mid signal, the channels `d` apart on either side."""
    left = np.full(1000, 10000 + d, dtype=np.int16)
    right = np.full(1000, 10000 - d, dtype=np.int16)
    return np.stack([left, right], axis=1)


def test_equal_channels_by_the_specs_side_level() -> None:
    assert gp.CONVERTER_PSP_PARAMS_MONO_SIDE_DB_MAX == -60
    same = channels.judge(_stereo(0))
    assert same == channels.Measure(2, 0, None, True, 1000)  # with the sample frames the decode gave
    quiet = channels.judge(_stereo(8))  # side 4 * 64 over mid 4e8: -61.9 dB
    assert quiet.equal and quiet.side_db == -61.9 and quiet.max_diff == 16
    loud = channels.judge(_stereo(12))  # side 4 * 144 over mid 4e8: -58.4 dB
    assert not loud.equal and loud.side_db == -58.4
    assert channels.judge(np.zeros((10, 1), dtype=np.int16)) == channels.Measure(1, 0, None, True, 10)
