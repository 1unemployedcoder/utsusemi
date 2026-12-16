# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: audio.md sections 2-5 (layout R, routing by use, loops, memory), ADR-0023, ADR-0024,
# spec/formats.toml `[asset.clip]` (the ADPCM block), spec/bytecode.toml (the audio ops).
"""Pass 7, part one: the format and path of every sound by the op that plays it and its length (docs/design/subsystems/
converter.md section 3; ADR-0023; audio.md section 3; decision D7 of wave 4), and the loop of a looping clip
(ADR-0024; audio.md section 4).

- `MUS_PLAY` (any channel group): an MP3 stream, but a looping sound up to `converter.psp.params.se_clip_max_s` is a
  looping SAS clip with its loop aligned (ruling W4-R7: the original layers short loops on several channels, which as
  streams would need more decoders than the runtime has). `SE_PLAY` up to that length: a SAS clip in ADPCM, a looping
  one with its loop aligned; longer: an MP3 stream (a looping one loops sample-exactly). `VOICE_PLAY`: a SAS clip.
  `MOVIE`: the movie's own MP3 stream. One asset has one format, so an asset two uses would give two formats fails
  the pass (`RouteError`).
- All PCM is 44.1 kHz (`formats.meta.pcm_rate_hz`, INV-AUD-4): a sound at another rate is resampled, its sample count
  scaled (rounded up, as the encoders' resampler counts). The samples are those the decode gives (the front end's
  channel measurement), which the encoders store: they can differ from the header's frame count, more or
  fewer (ruling LR-85), so a clip's buffer, a looping clip's alignment and a stream's header bound follow them; the
  play length stays the header's (`ir.plan`, ruling LR-66).
- A sound is stored mono where its channels are equal (the front end measures it, audio.md section 3); a stereo clip
  is two clips, two SAS voices and two buffers.
- A clip's buffer holds its ADPCM blocks (`[asset.clip]` `adpcm_block_samples` samples in `adpcm_block_bytes`),
  rounded up to the DMA granule (`runtime.mem.params.dma_align_bytes`, as the replay slot's derivation does).
- A looping clip (ADR-0024): its intro is padded in front with the silence that puts the loop's start on a block
  boundary (at most a block less one sample), and its body resampled to the nearest whole number of blocks (at least
  one), so the pitch error is at most half a block over the body's length (`Loop`).
- A stream's header and frame index (`[asset.stream]`: the header, a byte offset per `index_every_frames` frames, a
  padding bit per frame) are what the runtime's decoder slot holds while it plays (ruling LR-34): `meta_bytes` bounds
  them from the stream's samples (its MP3 frames hold the encoder's delay, the samples and at most a frame of
  padding)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction

from ..common import ConverterError
from ..gen import formats as fmt
from ..gen import params

RATE = fmt.META_PCM_RATE_HZ
BLOCK = fmt.ASSET_CLIP_ADPCM_BLOCK_SAMPLES
BLOCK_BYTES = fmt.ASSET_CLIP_ADPCM_BLOCK_BYTES
DMA = params.RUNTIME_MEM_PARAMS_DMA_ALIGN_BYTES
CLIP_MAX_S = params.CONVERTER_PSP_PARAMS_SE_CLIP_MAX_S
USES = ("MUS_PLAY", "SE_PLAY", "VOICE_PLAY", "MOVIE")


class RouteError(ConverterError):
    """A sound the routing cannot place: one asset two uses give two formats, or a sound without its facts."""


@dataclass(frozen=True)
class Sound:
    """A sound as the front end gives it: its sample frames (the header's: its play length) and rate, the channels it is
    stored with (one where they are equal), the sample frames its decode gives (what the encoders store) and its loop
    start (sample frames; None: it does not loop; a loop runs to the end)."""

    frames: int
    rate: int
    channels: int
    decoded: int
    loop_start: int | None = None

    @property
    def seconds(self) -> Fraction:
        return Fraction(self.frames, self.rate)


@dataclass(frozen=True)
class Loop:
    """A looping clip's alignment (ADR-0024), in samples at 44.1 kHz: the silence padded in front, the intro (loop
    start), the body before and after it is resampled; its pitch error (relative)."""

    lead: int
    intro: int
    body: int
    resampled: int

    @property
    def error(self) -> Fraction:
        return Fraction(abs(self.resampled - self.body), self.body)


@dataclass(frozen=True)
class Route:
    """A sound's route: the use that decides it, its path (`stream`, `clip`, `movie`), its format (`mp3`, `adpcm`), its
    channels, its decoded samples at 44.1 kHz, whether it loops, a clip's buffer bytes per channel and a looping clip's
    alignment."""

    use: str
    path: str
    format: str
    channels: int
    samples: int
    loops: bool
    clip_bytes: int = 0
    loop: Loop | None = None


def resampled(frames: int, rate: int) -> int:
    """The sample count at 44.1 kHz (rounded up)."""
    return -(-frames * RATE // rate)


def clip_bytes(samples: int) -> int:
    """A clip buffer's bytes: whole ADPCM blocks, rounded up to the DMA granule."""
    raw = -(-samples // BLOCK) * BLOCK_BYTES
    return -(-raw // DMA) * DMA


def align(intro: int, body: int) -> Loop:
    """A looping clip's alignment (see the module text): `intro` and `body` in samples at 44.1 kHz."""
    if body <= 0:
        raise RouteError("a loop with no body")
    lead = -intro % BLOCK
    return Loop(lead, intro, body, max(1, (2 * body + BLOCK) // (2 * BLOCK)) * BLOCK)


def route_of(use: str, s: Sound) -> Route:
    """One sound's route by the op that plays it (see the module text)."""
    n = resampled(s.decoded, s.rate)
    loops = s.loop_start is not None
    if use == "MOVIE":
        return Route(use, "movie", "mp3", 2, n, False)
    short = s.seconds <= CLIP_MAX_S
    if (use == "MUS_PLAY" and not (loops and short)) or (use == "SE_PLAY" and not short):
        return Route(use, "stream", "mp3", s.channels, n, loops)
    if use not in USES:
        raise RouteError(f"{use} plays no sound")
    if not loops or use == "VOICE_PLAY":
        return Route(use, "clip", "adpcm", s.channels, n, False, clip_bytes(n))
    assert s.loop_start is not None
    intro = resampled(s.loop_start, s.rate)
    lp = align(intro, n - intro)
    return Route(use, "clip", "adpcm", s.channels, n, True, clip_bytes(lp.lead + lp.intro + lp.resampled), lp)


def routes(uses: Iterable[tuple[str, str]], sounds: Mapping[str, Sound]) -> dict[str, Route]:
    """Every played sound's route: `uses` the (op, asset) pairs of the IR, `sounds` the facts by asset (a movie needs
    none)."""
    out: dict[str, Route] = {}
    for use, asset in sorted(set(uses)):
        s = sounds.get(asset)
        if s is None:
            if use != "MOVIE":
                raise RouteError(f"{use} plays a sound without its facts ({asset.split(':', 1)[0]})")
            s = Sound(0, RATE, 2, 0)
        r = route_of(use, s)
        old = out.get(asset)
        if old is not None and (old.path, old.format) != (r.path, r.format):
            raise RouteError(f"one asset routed two ways: {old.use} as {old.path}, {use} as {r.path}")
        out.setdefault(asset, r)
    return out


SAMPLES_PER_FRAME = 1152  # MPEG-1 Layer III
LAME_DELAY = fmt.ASSET_STREAM_LAME_DELAY_SAMPLES


def meta_bytes(samples: int) -> int:
    """The most bytes a stream of `samples` (at 44.1 kHz) has in its header and frame index (see the module text): its
    frames are at most the delay and the samples in whole frames plus one of padding."""
    frames = -(-(LAME_DELAY + samples) // SAMPLES_PER_FRAME) + 1
    every = fmt.ASSET_STREAM_INDEX_EVERY_FRAMES
    return fmt.AssetStream.FORMAT.size + 4 * -(-frames // every) + -(-frames // 8)
