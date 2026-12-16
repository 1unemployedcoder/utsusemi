# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: audio.md sections 2 and 4 (all PCM at one rate, loops), ADR-0024 (a loop body resampled to whole
# ADPCM blocks), converter.md section 5 (floating point quantised by an explicit rounding rule); band-limited
# interpolation with a Kaiser-windowed sinc, a public signal-processing method.
"""PCM at the package's one rate (`meta.pcm_rate_hz`; INV-AUD-4; audio.md section 2): the resampler the audio encoders
run before they encode (`records.clip`, `mp3.encode`), so a sound at another rate (a few sound effects, the movies'
audio) and a loop body stretched to whole ADPCM blocks (ADR-0024) take one mechanism.

- A sample of the output at source position t (in source samples) is the source band-limited around t: the sum of the
  source samples j weighted by a Kaiser-windowed sinc of t - j (`ZEROS` zero crossings of the lower of the two rates on
  each side, window parameter `BETA`, cut off at `ROLLOFF` of the lower rate's Nyquist frequency), the weights of each
  sample normalised to sum one (a constant stays that constant). Positions are exact rationals; the arithmetic is
  float64 in a fixed order, and each sample is rounded to the nearest integer, ties to even, and clipped to 16 bits
  (converter.md section 5: the same bytes on every run).
- Without a loop: `ir.route.resampled(n, rate)` samples (the ceiling of n x the rate ratio), sample k at source
  position k x rate / `RATE`, the source zero outside itself.
- With a loop (start, end): the intro (the samples before the loop) on that grid, `resampled(start, rate)` samples;
  the body as one period of the periodic signal the loop plays: `body` samples (default the body's length on the grid)
  evenly spaced over the source's period, the first where the intro's grid puts the next sample, so every pass of the
  loop decodes the same samples and the seam is continuous; then the tail after the loop (never heard while it loops)
  on the grid. The intro and the tail see the body continued periodically beyond the loop's start.
- At the package's rate with the body's own length, the PCM is returned as it is."""

from __future__ import annotations

from collections.abc import Callable
from fractions import Fraction
from math import ceil, gcd

import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..gen import formats as gf
from ..ir.route import resampled

RATE = gf.META_PCM_RATE_HZ
ZEROS = (
    64  # zero crossings of the lower rate's sinc on each side: a transition band of a few % of its Nyquist frequency
)
BETA = 12.0  # the Kaiser window's parameter: stop-band rejection beyond 100 dB, below 16 bits
ROLLOFF = 0.95  # the cut-off relative to the lower rate's Nyquist frequency: images and aliases fall in the stop band
CHUNK = 4096  # output samples computed at once (bounds the memory of the gathered taps)
NUM_MAX = 1 << 62  # the exact positions' numerators stay within int64

Pcm = npt.NDArray[np.int16]
Floats = npt.NDArray[np.float64]


class PcmError(ConverterError):
    """PCM the resampler cannot take: not 16-bit mono or stereo, a loop outside it or without a body, a rate of zero,
    a sound too long for exact positions."""


def _kernel(frac: Floats, offs: npt.NDArray[np.int64], cut: float, reach: int) -> Floats:
    """The normalised weights of taps at `offs` from the floor of a position whose fractional parts are `frac`."""
    d = frac[:, None] - offs[None, :].astype(np.float64)
    window = np.i0(BETA * np.sqrt(np.clip(1.0 - (d / reach) ** 2, 0.0, None))) / np.i0(BETA)
    w = cut * np.sinc(cut * d) * window
    out: Floats = w / w.sum(axis=1, keepdims=True)
    return out


def _render(
    src: Callable[[npt.NDArray[np.int64]], Floats], t0: Fraction, step: Fraction, count: int, ratio: Fraction
) -> Floats:
    """`count` samples at source positions t0 + k x step of the signal whose samples `src` gives (float64, (taps,
    channels) per row of indices), band-limited for `ratio` output samples per source sample."""
    lower = min(Fraction(1), ratio)
    reach = ceil(ZEROS / lower)
    cut = float(lower) * ROLLOFF
    offs = np.arange(-reach + 1, reach + 1, dtype=np.int64)
    q = t0.denominator * step.denominator // gcd(t0.denominator, step.denominator)
    a, b = int(t0 * q), int(step * q)
    if count and max(abs(a), abs(a + (count - 1) * b), q) >= NUM_MAX:
        raise PcmError(f"a sound of {count} samples too long for exact positions")
    parts: list[Floats] = []
    for first in range(0, count, CHUNK):
        k = np.arange(first, min(count, first + CHUNK), dtype=np.int64)
        base, phase = np.divmod(a + k * b, q)
        phases, inverse = np.unique(phase, return_inverse=True)
        weights = _kernel(phases.astype(np.float64) / q, offs, cut, reach)[inverse]
        taps = src(base[:, None] + offs[None, :])
        parts.append((weights[:, :, None] * taps).sum(axis=1))
    return np.concatenate(parts) if parts else np.zeros((0, 1))


def _quantised(v: Floats) -> Pcm:
    out: Pcm = np.clip(np.rint(v), -32768, 32767).astype(np.int16)
    return out


def resample(
    pcm: Pcm, rate: int, loop: tuple[int, int] | None = None, body: int | None = None
) -> tuple[Pcm, tuple[int, int] | None]:
    """PCM (samples, channels) int16 at `rate` at the package's rate, and its loop there (see the module text)."""
    if pcm.ndim != 2 or pcm.shape[1] not in (1, 2) or pcm.dtype != np.int16:
        raise PcmError(f"not mono or stereo 16-bit PCM: {pcm.dtype} {pcm.shape}")
    if rate <= 0:
        raise PcmError(f"PCM at {rate} Hz")
    n = len(pcm)
    ratio = Fraction(RATE, rate)
    x = pcm.astype(np.float64)
    if loop is None:
        if rate == RATE:
            return pcm, None
        padded = np.concatenate([np.zeros((1, x.shape[1])), x, np.zeros((1, x.shape[1]))])

        def plain(j: npt.NDArray[np.int64]) -> Floats:
            out: Floats = padded[np.clip(j + 1, 0, n + 1)]
            return out

        return _quantised(_render(plain, Fraction(0), 1 / ratio, resampled(n, rate), ratio)), None
    start, end = loop
    if not 0 <= start < end <= n:
        raise PcmError(f"a loop {loop} outside the {n} samples")
    period = end - start
    intro, tail = resampled(start, rate), resampled(n, rate) - resampled(end, rate)
    m = body if body is not None else resampled(end, rate) - intro
    if m <= 0:
        raise PcmError(f"a loop body of {m} samples")
    if rate == RATE and m == period:
        return pcm, (start, end)
    zero = np.zeros((1, x.shape[1]))
    ext = np.concatenate([zero, x[:start], x[start:end]])  # index 0: before the source; 1..: the intro, the body

    def looped(j: npt.NDArray[np.int64]) -> Floats:
        """The intro, the body continued periodically after it, silence before the start."""
        k = np.where(j < start, j + 1, start + 1 + (j - start) % period)
        out: Floats = ext[np.where(j < 0, 0, k)]
        return out

    def periodic(j: npt.NDArray[np.int64]) -> Floats:
        out: Floats = x[start + (j - start) % period]
        return out

    padded = np.concatenate([zero, x, zero])

    def after(j: npt.NDArray[np.int64]) -> Floats:
        out: Floats = padded[np.clip(j + 1, 0, n + 1)]
        return out

    grid = 1 / ratio
    head = x[:start] if rate == RATE else _render(looped, Fraction(0), grid, intro, ratio)
    cycle = _render(periodic, intro * grid, Fraction(period, m), m, Fraction(m, period))
    rest = x[end:] if rate == RATE else _render(after, resampled(end, rate) * grid, grid, tail, ratio)
    out = _quantised(np.concatenate([head.reshape(-1, x.shape[1]), cycle, rest.reshape(-1, x.shape[1])]))
    return out, (intro, intro + m)
