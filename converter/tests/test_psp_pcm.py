# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (tones built here from numbers).
"""The PCM resampler (utsusemi.psp.pcm) and the clips it feeds (utsusemi.psp.records): a tone at another rate becomes
the same tone at the package's rate to the last bit, with `ir.route`'s sample count; the same bytes on every run; PCM at
the package's rate untouched; a loop's body resampled as one period, so its seam is the steady tone's; a looping clip
aligned to whole ADPCM blocks with nothing padded inside its loop (ADR-0024); the refusals."""

from __future__ import annotations

import numpy as np
import pytest

from utsusemi.gen import formats as gf
from utsusemi.ir import route
from utsusemi.psp import pcm, records, vag

RATE = gf.META_PCM_RATE_HZ
BLOCK = gf.ASSET_CLIP_ADPCM_BLOCK_SAMPLES


def _tone(n: int, rate: int, hz: float, first: int = 0, channels: int = 1) -> np.ndarray:
    t = np.arange(first, first + n)
    v = np.round(12000 * np.sin(2 * np.pi * hz * t / rate)).astype(np.int16)
    return np.repeat(v[:, None], channels, axis=1)


@pytest.mark.parametrize("rate", [22050, 32000, 48000])
def test_a_tone_at_another_rate_is_the_same_tone_at_the_package_rate(rate: int) -> None:
    # INV-AUD-4: every PCM at the package's rate; ir.route's count; the tone to a step of rounding away from its ends
    x = _tone(rate // 2, rate, 1000.0, channels=2)
    y, loop = pcm.resample(x, rate)
    assert loop is None and y.dtype == np.int16 and len(y) == route.resampled(len(x), rate)
    want = _tone(len(y), RATE, 1000.0, channels=2)
    assert np.abs(y[500:-500].astype(int) - want[500:-500]).max() <= 1
    again, _ = pcm.resample(x, rate)
    assert again.tobytes() == y.tobytes()  # the same bytes on every run (INV-CONV-1)


def test_pcm_at_the_package_rate_is_untouched() -> None:
    x = _tone(1000, RATE, 440.0)
    assert pcm.resample(x, RATE)[0] is x
    assert pcm.resample(x, RATE, (100, 1000)) == (x, (100, 1000))


@pytest.mark.parametrize(("rate", "hz", "loop"), [(22050, 441.0, (5000, 22050)), (48000, 480.0, (4800, 48000))])
def test_a_loop_body_is_one_period_so_its_seam_is_the_steady_tone(rate: int, hz: float, loop: tuple[int, int]) -> None:
    # ADR-0024's body resampled as a period: the body played twice is the tone running on, across the seam too
    x = _tone(loop[1], rate, hz)
    y, got = pcm.resample(x, rate, loop)
    assert got is not None
    start, end = got
    assert (start, end) == (route.resampled(loop[0], rate), route.resampled(loop[1], rate))
    body = y[start:end, 0].astype(int)
    twice = np.concatenate([body, body])
    assert np.abs(twice - _tone(len(twice), RATE, hz, first=start)[:, 0]).max() <= 1
    assert np.abs(y[500:start, 0].astype(int) - _tone(start, RATE, hz)[500:, 0]).max() <= 1  # the intro on the grid


def test_a_body_stretched_to_whole_blocks_keeps_the_intro_and_its_period() -> None:
    # ADR-0024: at the package's rate the intro is copied; the body becomes the nearest whole number of blocks
    x = _tone(1000 + 83 * 147, RATE, 300.0)  # a body of 83 whole periods of 147 samples: 12 201, not whole blocks
    lp = route.align(1000, 83 * 147)
    y, got = pcm.resample(x, RATE, (1000, len(x)), lp.resampled)
    assert got == (1000, 1000 + lp.resampled) and lp.resampled % BLOCK == 0 and lp.resampled != 83 * 147
    assert (y[:1000] == x[:1000]).all()
    body = y[1000:, 0].astype(int)
    seam = np.abs(np.diff(np.concatenate([body[-50:], body[:50]])))
    assert seam.max() <= np.abs(np.diff(body)).max() + 1  # no step at the seam beyond the tone's own


def test_a_looping_clip_has_whole_blocks_and_no_padding_in_its_loop() -> None:
    # ADR-0024, INV-AUD-4: lead in front, the body in whole blocks, the loop's passes identical; another rate resampled
    for rate in (RATE, 22050):
        x = _tone(rate * 3 // 10, rate, 300.0)[:, 0].tolist()
        c = records.clip(x, rate, loop_start=1000, duration_us=300_023)
        intro = route.resampled(1000, rate)
        lp = route.align(intro, route.resampled(len(x), rate) - intro)
        h = c.header
        assert h.rate == RATE and h.lead_samples == lp.lead
        assert h.duration_us == 300_023  # the play length given (the timeline's, ruling LR-66), not the samples'
        assert h.loop_start_block * BLOCK == lp.lead + intro
        assert h.blocks * BLOCK == lp.lead + intro + lp.resampled  # nothing padded after the loop body
        passes = vag.loop_passes(c.blocks, h.loop_start_block, 2)
        assert passes[0] == passes[1]


def test_refusals() -> None:
    with pytest.raises(pcm.PcmError, match="16-bit"):
        pcm.resample(np.zeros((10, 3), np.int16), 22050)
    with pytest.raises(pcm.PcmError, match="outside"):
        pcm.resample(np.zeros((10, 1), np.int16), 22050, (5, 11))
    with pytest.raises(records.RecordError, match="loop from sample"):
        records.clip([0] * 10, RATE, loop_start=10, duration_us=1)
    with pytest.raises(records.RecordError, match="16 bits"):
        records.clip([40000], RATE, duration_us=1)
    for bad in (-1, 1 << 32):
        with pytest.raises(records.RecordError, match="u32 field"):
            records.clip([0] * 10, RATE, duration_us=bad)
