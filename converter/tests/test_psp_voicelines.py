# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Check 3 item 7 (a)'s voice lines (`psp.voicelines`, ruling LR-50): the package's mono voice clips of two seconds and
more, evenly spaced in their keys' hash order, rendered by the stream encoder with an index by key hash; seeded: a
short or stereo voice picked, a package with too few voices passing."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from utsusemi.common import fnv1a64
from utsusemi.ir import plan as pl
from utsusemi.ir.route import Route
from utsusemi.psp import voicelines as vl


def _voice(k: int, samples: int, channels: int = 1) -> pl.Asset:
    route = Route("voice", "clip", "adpcm", channels, samples, False)
    return pl.Asset(f"src:v.arc/v{k:03d}:{k:016x}", "voice", "clip", route=route)


def _plan(assets: list[pl.Asset]) -> pl.Plan:
    return pl.Plan((), tuple(assets), (), (), (), (), 2, 400)


class _Sources:
    def sound(self, key: str) -> tuple[np.ndarray, int, int | None]:
        t = np.arange(2 * 44100)
        return np.stack([(3000 * np.sin(t / 7)).astype(np.int16)] * 2, axis=1), 44100, None


def test_the_lines_are_long_mono_voices_spaced_over_their_hash_order() -> None:
    voices = [_voice(k, vl.MIN_SAMPLES) for k in range(40)]
    noise = [_voice(100, vl.MIN_SAMPLES - 1), _voice(101, 5 * 44100, channels=2)]
    picked = vl.pick(_plan([*noise, *voices]))
    assert len(picked) == 20 and len({a.identity for a in picked}) == 20
    assert not {a.identity for a in noise} & {a.identity for a in picked}, "a short or stereo voice picked"
    order = sorted(voices, key=lambda a: fnv1a64(a.identity.encode()))
    assert picked == order[::2]
    with pytest.raises(vl.VoiceLinesError, match="fewer than 20"):
        vl.pick(_plan(voices[:19]))


def test_the_lines_are_written_as_stream_blobs_with_their_index(tmp_path: Path) -> None:
    plan = _plan([_voice(k, vl.MIN_SAMPLES) for k in range(4)])
    assert vl.write(plan, _Sources(), tmp_path, 2) == 2  # type: ignore[arg-type]
    index = (tmp_path / "voices" / "index.txt").read_text().split("\n")
    first = vl.pick(plan, 2)[0]
    assert index[0] == f"00 {fnv1a64(first.identity.encode()):016x} {2 * 44100}"
    assert (tmp_path / "voices" / "01.str").stat().st_size > 1000
