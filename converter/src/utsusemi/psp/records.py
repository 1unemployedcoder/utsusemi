# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/formats.toml `[asset.clip]`, `[asset.movie]`, `[asset.track]`, `[asset.menu]`; audio.md
# sections 1 and 5 (SAS clips, the clip allocator), rulings LR-4 and W4-R19 (a clip's size in granules), LR-66 (its
# play length in us).
"""The assets the pack holds besides pictures (`texture`) and streams (`mp3`): SAS clips, movies, keyframe tracks and
menus, each as its header and body. An asset that names another asset or a curve (a clip's right channel, a movie's
audio, a track's curves) takes the pack's ids through `Ids` when the pack lays the package out.

- `clip`: mono PCM as VAG ADPCM blocks after an `[asset.clip]` header, at the package's one rate (INV-AUD-4: `pcm`
  resamples PCM at another rate); a looping clip as ADR-0024 aligns it (`ir.route.align`): its loop start put on a
  block by silence in front (`lead_samples`, at most a block less one sample) and its loop body resampled (`pcm`, one
  period of the loop) to the nearest whole number of blocks, so no padding falls inside the loop; `granules` is the
  clip's size in the clip allocator's granules (`ir.mixer.granules`, ruling W4-R19), a clip larger than the clip
  region refused; `duration_us` the play length the caller gives, the timeline's (`ir.plan.Asset.length_us`, ruling
  LR-66), not its samples' count.
- `movie`: a PSMF stream after an `[asset.movie]` header, from a sector boundary.
- `track`: an `[asset.track]` header and its keyframes, each keyframe's curve by its identity.
- `menu`: an `[asset.menu]` header and its buttons."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..gen import formats as gf
from ..gen import ops as g
from ..ir import mixer, route
from . import vag
from .pcm import resample

RATE = gf.META_PCM_RATE_HZ
BLOCK_SAMPLES = gf.ASSET_CLIP_ADPCM_BLOCK_SAMPLES
BLOCK_BYTES = gf.ASSET_CLIP_ADPCM_BLOCK_BYTES
NO_LOOP = 0xFFFFFFFF
U32 = 0xFFFFFFFF
CLIP_HEADER = gf.AssetClip.FORMAT.size
MOVIE_HEADER = gf.AssetMovie.FORMAT.size


class RecordError(ConverterError):
    """An asset its record cannot hold: a clip without samples, with a loop outside it, larger than the allocator or a
    play length outside its field, a track or menu past its counts."""


@dataclass(frozen=True)
class Ids:
    """The pack's ids: an asset identity to its id (0 for None), a curve identity to its table index."""

    asset: Callable[[str | None], int]
    curve: Callable[[str], int]


def granules(data_bytes: int) -> int:
    """The clip's size in the clip allocator's granules (see the module text); one larger than its region fails."""
    if data_bytes > mixer.REGION:
        raise RecordError(f"a clip of {data_bytes} bytes is larger than the clip region's {mixer.REGION}")
    return mixer.granules(data_bytes)


@dataclass(frozen=True)
class Clip:
    """A SAS clip: its header without its partner and its ADPCM blocks."""

    header: gf.AssetClip
    blocks: bytes

    def blob(self, ids: Ids, partner: str | None = None) -> bytes:
        h = self.header
        return (
            gf.AssetClip(
                rate=h.rate,
                blocks=h.blocks,
                loop_start_block=h.loop_start_block,
                lead_samples=h.lead_samples,
                channels=h.channels,
                granules=h.granules,
                duration_us=h.duration_us,
                partner=ids.asset(partner),
            ).pack()
            + self.blocks
        )


def clip(
    pcm: Sequence[int] | npt.NDArray[np.int16], rate: int, loop_start: int | None = None, *, duration_us: int
) -> Clip:
    """The clip of mono int16 samples at `rate`, looping from sample `loop_start` to the end when given, that plays for
    `duration_us` (see the module text)."""
    if not len(pcm):
        raise RecordError("a clip without samples")
    if not 0 <= duration_us <= U32:
        raise RecordError(f"a clip's play length of {duration_us} us outside its u32 field")
    if loop_start is not None and not 0 <= loop_start < len(pcm):
        raise RecordError(f"a loop from sample {loop_start} of {len(pcm)}")
    src = np.asarray(pcm, dtype=np.int64)
    if src.min() < -32768 or src.max() > 32767:
        raise RecordError("a clip's samples outside 16 bits")
    mono = src.astype(np.int16)[:, None]
    lead, start = 0, None
    if loop_start is None:
        out, _ = resample(mono, rate)
    else:
        intro = route.resampled(loop_start, rate)
        lp = route.align(intro, route.resampled(len(pcm), rate) - intro)
        out, _ = resample(mono, rate, (loop_start, len(pcm)), lp.resampled)
        lead, start = lp.lead, (lp.lead + intro) // BLOCK_SAMPLES
    padded = np.concatenate((np.zeros(lead, dtype=np.int16), out[:, 0]))
    try:
        blocks = vag.encode(padded, start, loop_start is not None)
    except ValueError as e:
        raise RecordError(f"a clip's loop: {e}") from None
    header = gf.AssetClip(
        rate=RATE,
        blocks=len(blocks) // BLOCK_BYTES,
        loop_start_block=NO_LOOP if start is None else start,
        lead_samples=lead,
        channels=1,
        granules=granules(len(blocks)),
        duration_us=duration_us,
        partner=0,
    )
    return Clip(header, blocks)


def movie(psmf: bytes, frames: int, fps: tuple[int, int], crop: int, audio: str, ids: Ids, duration_us: int) -> bytes:
    """A movie asset: the header naming its audio stream and its play length `duration_us` (the timeline's, the
    source container's duration: `ir.plan.Asset.length_us`; ruling LR-87), the PSMF from the next sector."""
    if duration_us <= 0:
        raise RecordError(f"a movie of {duration_us} us")
    at = -(-MOVIE_HEADER // gf.META_SECTOR) * gf.META_SECTOR
    header = gf.AssetMovie(
        psmf_offset=at,
        psmf_size=len(psmf),
        audio=ids.asset(audio),
        frames=frames,
        fps_num=fps[0],
        fps_den=fps[1],
        duration_us=duration_us,
        crop=crop,
    )
    return header.pack() + bytes(at - MOVIE_HEADER) + psmf


@dataclass(frozen=True)
class Keyframe:
    """A track keyframe (`[asset.track]` item): time, position (px), scale, opacity, angle and its curve."""

    time_ms: int
    x: int
    y: int
    scale: int
    opacity: int
    angle: int
    curve: str


def track(keyframes: Sequence[Keyframe], props: int, loop: int | None, ids: Ids) -> bytes:
    """A track asset: the header (`style` bit 0 when it loops from keyframe `loop`), then its keyframes."""
    if not 0 < len(keyframes) <= g.LIMITS["keyframes"]:
        raise RecordError(f"a track of {len(keyframes)} keyframes (at most {g.LIMITS['keyframes']})")
    if loop is not None and not 0 <= loop < len(keyframes):
        raise RecordError(f"a track looping from keyframe {loop} of {len(keyframes)}")
    head = gf.AssetTrack(count=len(keyframes), style=0 if loop is None else 1, props=props, loop=loop or 0).pack()
    items = b"".join(
        gf.AssetTrackItem(
            time_ms=k.time_ms, x=k.x, y=k.y, scale=k.scale, opacity=k.opacity, angle=k.angle, curve=ids.curve(k.curve)
        ).pack()
        for k in keyframes
    )
    return head + items


@dataclass(frozen=True)
class Button:
    """A menu button (`[asset.menu]` item): its label's text id, the flag that enables it, its position."""

    label: int
    enable_gflag: int
    x: int
    y: int


def menu(buttons: Sequence[Button]) -> bytes:
    """A menu asset: the header, then its buttons."""
    head = gf.AssetMenu(buttons=len(buttons)).pack()
    return head + b"".join(
        gf.AssetMenuItem(label=b.label, enable_gflag=b.enable_gflag, x=b.x, y=b.y).pack() for b in buttons
    )
