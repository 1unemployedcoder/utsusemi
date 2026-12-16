# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: check3.md item 7 (a), spec/tests.toml `check3.item7`, spec/formats.toml `[asset.stream]`; ruling
# LR-50.
"""Check 3 item 7 (a)'s voice lines (ruling LR-50): the same `check3.item7.voice_lines` voices the package holds as
ADPCM clips, rendered as MP3 from their source for the owner's blind A/B, written beside the Check 3 program on the
card (outside the repository: game data).

The lines: the package's mono voice clips of at least `MIN_SAMPLES` (an A/B needs speech, not a breath), in the order
of their keys' FNV-1a 64, taken evenly spaced across it (every character's lines can fall in). Each is decoded from its
source as the package's clip is (`Sources.sound`, the channels' mean where the route stores it mono) and encoded by the
stream encoder with the clip's play length (`psp.mp3`: the package's MP3 path, a `[asset.stream]` blob the runtime's
stream player reads). Written:
`voices/NN.str` and `voices/index.txt`, one line `NN <key FNV-1a 64, 16 hex digits> <samples>` per voice, by which the
program finds the same voice's clip in the package (its units' key tables)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from ..common import ConverterError, fnv1a64
from ..gen import tests
from . import mp3

if TYPE_CHECKING:
    from ..ir import plan as pl
    from .package import Sources

MIN_SAMPLES = 2 * 44100  # two seconds at the package's rate (formats.toml meta.pcm_rate_hz)


class VoiceLinesError(ConverterError):
    """A package with fewer voice clips than the comparison's lines."""


def pick(plan: pl.Plan, n: int = tests.CHECK3_ITEM7_VOICE_LINES) -> list[pl.Asset]:
    """The `n` voice lines (see the module text)."""
    voices = [
        a
        for a in plan.assets
        if a.cls == "voice" and a.kind == "clip" and not a.derived and a.route is not None
        if a.route.channels == 1 and a.route.samples >= MIN_SAMPLES
    ]
    if len(voices) < n:
        raise VoiceLinesError(f"the package holds {len(voices)} mono voice clips of two seconds, fewer than {n}")
    voices.sort(key=lambda a: fnv1a64(a.identity.encode()))
    return [voices[k * len(voices) // n] for k in range(n)]


def write(plan: pl.Plan, sources: Sources, folder: Path, n: int = tests.CHECK3_ITEM7_VOICE_LINES) -> int:
    """The lines' MP3 renderings and their index into `folder`/voices (see the module text); the lines written."""
    from .package import _mono

    out = folder / "voices"
    out.mkdir(parents=True, exist_ok=True)
    index: list[str] = []
    for k, a in enumerate(pick(plan, n)):
        pcm, rate, _ = sources.sound(a.identity)
        stream = mp3.encode(_mono(pcm), rate, duration_us=a.length_us)
        (out / f"{k:02d}.str").write_bytes(stream.blob())
        index.append(f"{k:02d} {fnv1a64(a.identity.encode()):016x} {stream.header.total_samples}")
    (out / "index.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    return len(index)
