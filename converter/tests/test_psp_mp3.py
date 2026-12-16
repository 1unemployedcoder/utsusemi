# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (tones built here from numbers).
"""The MP3 stream encoder (utsusemi.psp.mp3): CBR frames of the spec's size with the padding bit, the Info tag's delay
and padding adding up, the decoder delay, the frame index and the seek through it, loops, mono and stereo, the same
bytes on every run, PCM at another rate resampled, and the refusals (a frame of another kind)."""

from __future__ import annotations

import numpy as np
import pytest

from utsusemi.gen import formats as gf
from utsusemi.ir import route
from utsusemi.psp import mp3

RATE = gf.META_PCM_RATE_HZ
LENGTH_US = 3_002_971  # the fixture's play length as the timeline gives it: not its PCM's 3 s


def _tone(seconds: float, channels: int) -> np.ndarray:
    t = np.arange(int(seconds * RATE))
    left = np.sin(2 * np.pi * 441 * t / RATE) * 8000
    right = np.sin(2 * np.pi * 551.25 * t / RATE) * 6000
    both = np.stack([left, right], axis=1)[:, :channels]
    return np.round(both).astype(np.int16)


@pytest.fixture(scope="module")
def stereo() -> tuple[np.ndarray, mp3.Stream]:
    pcm = _tone(3.0, 2)
    return pcm, mp3.encode(pcm, RATE, (RATE // 2, 2 * RATE), duration_us=LENGTH_US)


def test_a_stream_holds_cbr_frames_after_its_header_and_index(stereo: tuple[np.ndarray, mp3.Stream]) -> None:
    pcm, s = stereo
    blob = s.blob()
    hd = gf.AssetStream.unpack(blob)
    data = blob[hd.data_offset :]
    got = mp3.frames(data)
    assert len(got) == hd.frames and sum(f.size for f in got) == len(data)
    assert {f.size for f in got} <= {mp3.FRAME_BYTES, mp3.FRAME_BYTES + 1} and any(f.padding for f in got)
    assert hd.data_offset % gf.META_SECTOR == 0 and hd.index_offset == mp3.HEADER
    assert (hd.rate, hd.channels, hd.total_samples) == (RATE, 2, len(pcm))
    assert (hd.loop_start, hd.loop_end) == (RATE // 2, 2 * RATE)
    # the play length is the one given (the timeline's, ruling LR-66), not the PCM's 3 000 000 us
    assert hd.duration_us == LENGTH_US
    # the decoder delay is LAME's encoder delay plus the ISO decoder's (audio.md section 1)
    assert hd.decoder_delay == gf.ASSET_STREAM_LAME_DELAY_SAMPLES + gf.ASSET_STREAM_DECODER_DELAY_SAMPLES
    assert hd.frames * mp3.SAMPLES_PER_FRAME >= hd.decoder_delay - mp3.ISO_DELAY + len(pcm)


def test_the_frame_index_seeks_to_every_frame(stereo: tuple[np.ndarray, mp3.Stream]) -> None:
    _, s = stereo
    blob = s.blob()
    hd = gf.AssetStream.unpack(blob)
    offsets = [f.offset for f in mp3.frames(blob[hd.data_offset :])]
    assert [mp3.seek(blob, k) for k in range(hd.frames)] == offsets
    assert mp3.seek(blob, hd.frames) == len(blob) - hd.data_offset
    with pytest.raises(mp3.Mp3Error):
        mp3.seek(blob, hd.frames + 1)


def test_the_index_is_what_the_seek_reads(stereo: tuple[np.ndarray, mp3.Stream]) -> None:
    # seeded: a padding bit flipped in the index moves every later seek of its group by one byte
    _, s = stereo
    blob = bytearray(s.blob())
    hd = gf.AssetStream.unpack(bytes(blob))
    groups = -(-hd.frames // mp3.EVERY)
    good = [mp3.seek(bytes(blob), k) for k in range(mp3.EVERY)]
    blob[hd.index_offset + 4 * groups] ^= 1  # frame 0's padding bit
    bad = [mp3.seek(bytes(blob), k) for k in range(mp3.EVERY)]
    assert bad[0] == good[0] and all(abs(b - g) == 1 for b, g in zip(bad[1:], good[1:], strict=True))


def test_mono_streams_and_no_loop() -> None:
    pcm = _tone(1.0, 1)
    s = mp3.encode(pcm, RATE, duration_us=1_000_000)
    hd = s.header
    assert (hd.channels, hd.loop_start, hd.loop_end) == (1, mp3.NO_LOOP, 0)
    assert all(f.mono for f in mp3.frames(s.blob()[hd.data_offset :]))


def test_the_same_pcm_gives_the_same_bytes(stereo: tuple[np.ndarray, mp3.Stream]) -> None:
    pcm, s = stereo
    assert mp3.encode(pcm, RATE, (RATE // 2, 2 * RATE), duration_us=LENGTH_US).blob() == s.blob()  # every run


def test_pcm_at_another_rate_is_resampled_with_its_loop() -> None:
    # INV-AUD-4: the stream is at the package's rate whatever the source's; the loop moves with the samples
    pcm = _tone(0.5, 2)
    s = mp3.encode(pcm, 48000, (4800, len(pcm)), duration_us=500_000)
    hd = gf.AssetStream.unpack(s.blob())
    n = route.resampled(len(pcm), 48000)
    assert (hd.rate, hd.total_samples) == (RATE, n)
    assert (hd.loop_start, hd.loop_end) == (route.resampled(4800, 48000), n)


def test_refusals() -> None:
    with pytest.raises(mp3.Mp3Error, match="loop"):
        mp3.encode(_tone(0.1, 1), RATE, (10, 10**6), duration_us=100_000)
    with pytest.raises(mp3.Mp3Error, match="16-bit"):
        mp3.encode(_tone(0.1, 1).astype(np.int32), RATE, duration_us=100_000)
    for bad in (-1, 1 << 32):
        with pytest.raises(mp3.Mp3Error, match="u32 field"):
            mp3.encode(_tone(0.1, 1), RATE, duration_us=bad)


def test_a_frame_of_another_bit_rate_is_refused(stereo: tuple[np.ndarray, mp3.Stream]) -> None:
    _, s = stereo
    blob = bytearray(s.blob())
    hd = gf.AssetStream.unpack(bytes(blob))
    data = bytearray(blob[hd.data_offset :])
    data[2] = (data[2] & 0x0F) | 0xA0  # 160 kbit/s
    with pytest.raises(mp3.Mp3Error, match="kbit/s"):
        mp3.frames(bytes(data))


def test_the_info_tag_must_add_up(monkeypatch: pytest.MonkeyPatch) -> None:
    real = mp3.info_tag
    monkeypatch.setattr(mp3, "info_tag", lambda data, first: (real(data, first)[0] + 1, real(data, first)[1]))
    with pytest.raises(mp3.Mp3Error, match="do not hold"):
        mp3.encode(_tone(0.2, 1), RATE, duration_us=200_000)
