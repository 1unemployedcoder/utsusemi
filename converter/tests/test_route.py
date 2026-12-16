# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 7 (decision D7 of wave 4, ADR-0023, ADR-0024, audio.md sections 2-5): the route of a sound by its use and
length, a looping clip's alignment, the clip buffers' size, the clip allocator, and the mixer over a timeline - the
streams decoding with the degrade rule (INV-AUD-3), the SAS voices, the clip allocator, the loop pool, a SE_WAIT on a
loop - each check with its seeded error (R15)."""

from __future__ import annotations

import json
import math
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from utsusemi.cli import route as cli_route
from utsusemi.cli import timeline as ctl
from utsusemi.gen import ops as g
from utsusemi.gen import params
from utsusemi.ir import mixer as mx
from utsusemi.ir import model as ir
from utsusemi.ir import route as rt
from utsusemi.ir import timeline as tl

R = 44100
CURVE = ir.CurveRef("c")


def sound(seconds: float, channels: int = 1, loop_start: int | None = None, rate: int = R) -> rt.Sound:
    return rt.Sound(int(seconds * rate), rate, channels, int(seconds * rate), loop_start)


def test_a_sound_is_routed_by_the_op_that_plays_it_and_its_length() -> None:
    assert rt.route_of("MUS_PLAY", sound(5)).path == "stream"  # music: a stream at any length
    assert rt.route_of("MUS_PLAY", sound(25, loop_start=0)).path == "stream"
    short_loop = rt.route_of("MUS_PLAY", sound(14, loop_start=0))  # but a short loop: a looping clip (W4-R7)
    assert (short_loop.path, short_loop.loop is not None) == ("clip", True)
    assert rt.route_of("SE_PLAY", sound(20)).path == "clip"
    assert rt.route_of("SE_PLAY", sound(20.5)).path == "stream"
    assert rt.route_of("SE_PLAY", sound(30, loop_start=0)).loops  # a long loop: a stream that loops
    looped = rt.route_of("SE_PLAY", sound(3, loop_start=1000))
    assert (looped.path, looped.loop is not None) == ("clip", True)
    assert rt.route_of("VOICE_PLAY", sound(62.8)).path == "clip"  # a voice: a clip whatever its length
    assert rt.route_of("MOVIE", sound(0)).path == "movie"
    assert rt.route_of("SE_PLAY", sound(1, rate=22050)).samples == R  # resampled to 44.1 kHz


def test_a_clips_buffer_holds_the_samples_its_decode_gives_beyond_the_headers_frames(tmp_path: Path) -> None:
    """Ruling LR-85: the encoder stores every sample the decode gives, which can be more than the header's frame count
    (up to 1 037 on the real copies); the route sizes the clip buffer from the channel measurement's decoded length,
    so the clip allocator takes the clip at the bytes its record holds, while its play length stays the header's."""
    from utsusemi.bgi import resolve
    from utsusemi.psp import records

    key = "src:data04001.arc/v1:00000000000000bb"
    frames, decoded = 44100, 44100 + 1037
    res = resolve.Resolver.build([resolve.Entry("data04001.arc", "v1", ("v",), "voice", "", key, frames=frames, rate=R,
                                                channels=1)], ())  # fmt: skip
    m = {"channels": 1, "max_diff": 0, "side_db": None, "equal": True, "frames": decoded}  # `bgi.channels.Measure`
    measured = {"data04001.arc": {"entries": {"v1": m}}}
    (tmp_path / "channels.json").write_text(json.dumps(measured), encoding="utf-8")
    r = rt.routes([("VOICE_PLAY", key)], cli_route.sounds(res, tmp_path / "channels.json"))[key]
    clip = records.clip(np.zeros(decoded, dtype=np.int16), R, duration_us=10**6)
    assert len(clip.blocks) <= r.clip_bytes, "the clip's blocks exceed the buffer its route sized from the header"
    assert r.samples == decoded and resolve.lengths(res)[key] == 1000  # the play length: the header's frames
    measured["data04001.arc"]["entries"]["v1"].pop("frames")
    (tmp_path / "channels.json").write_text(json.dumps(measured), encoding="utf-8")
    with pytest.raises(rt.RouteError, match="decoded length"):  # a measurement from before the decoded length
        cli_route.sounds(res, tmp_path / "channels.json")


def test_one_asset_routed_two_ways_fails() -> None:
    """Seeded error (R15): an asset `MUS_PLAY` streams and `SE_PLAY` would make a clip."""
    with pytest.raises(rt.RouteError, match="two ways"):
        rt.routes([("MUS_PLAY", "a"), ("SE_PLAY", "a")], {"a": sound(2)})
    with pytest.raises(rt.RouteError, match="without its facts"):
        rt.routes([("SE_PLAY", "b")], {})


def test_a_loop_starts_on_a_block_and_its_body_is_whole_blocks_within_half_a_block() -> None:
    """ADR-0024: the lead puts the loop start on a block boundary (at most a block less one sample); the body is the
    nearest whole number of blocks; the pitch error is at most half a block over the body."""
    block = rt.BLOCK
    for intro in range(0, 3 * block):
        for body in (1, 13, 14, 15, block, 1000, 44099, 635040):
            lp = rt.align(intro, body)
            assert (lp.lead + intro) % block == 0 and lp.lead < block
            assert lp.resampled % block == 0 and lp.resampled >= block
            assert abs(lp.resampled - body) <= max(block // 2, block - body)
    assert rt.align(0, 30).resampled == 28 and rt.align(0, 43).resampled == 56


def test_a_clip_buffer_is_whole_blocks_in_the_dma_granule_as_the_replay_slot_is_derived() -> None:
    """The replay slot (spec/modules.toml) is the longest voice's 2 770 922 samples so sized."""
    assert rt.clip_bytes(2770922) == params.RUNTIME_AUDIO_PARAMS_REPLAY_SLOT_BYTES
    assert rt.clip_bytes(1) == 64 and rt.clip_bytes(28 * 4) == 64 and rt.clip_bytes(28 * 4 + 1) == 128


def test_the_clip_allocator_hands_out_the_lowest_free_run_of_granules_and_merges_freed_runs() -> None:
    """Ruling W4-R19: first fit in 64-byte granules; a freed run merges with its free neighbours."""
    b = mx.FirstFit(1024, 64)
    x, y, z = b.alloc(100), b.alloc(64), b.alloc(200)
    assert (x, y, z) == (0, 128, 192) and b.used == 128 + 64 + 256  # 2, 1 and 4 granules
    assert x is not None and y is not None and z is not None
    b.free(y)
    assert b.alloc(100) == 448 and b.alloc(64) == 128  # the hole of one granule fits only the second
    b.free(x)
    b.free(128)
    b.free(z)
    b.free(448)
    assert b.holes == [(0, 16)] and b.alloc(1024) == 0 and b.used == 1024
    with pytest.raises(mx.MixerError):
        b.free(64)
    with pytest.raises(mx.MixerError):
        mx.FirstFit(1024, 64).alloc(1025)


def test_the_clip_region_holds_what_its_granules_hold_where_a_buddy_allocator_rounds_up() -> None:
    """The measured reason of ruling W4-R19: eight clips of 768 KiB fill a 6 MiB region exactly, where a buddy
    allocator rounds each up to 1 MiB (six fit); the record's size in granules (formats.toml `[asset.clip]`)."""
    b = mx.FirstFit(6 << 20)
    assert all(b.alloc(768 * 1024) is not None for _ in range(8)) and b.alloc(64) is None
    assert b.used == 8 * 768 * 1024
    assert mx.FirstFit().size * mx.GRANULE == mx.REGION  # the mixer's own region: the spec's
    assert mx.granules(1) == 1 and mx.granules(64) == 1 and mx.granules(65) == 2


ROUTES = {
    "bgm": rt.route_of("MUS_PLAY", sound(100, 2, loop_start=0)),
    "se": rt.route_of("SE_PLAY", sound(2)),
    "loop": rt.route_of("SE_PLAY", sound(4, 1, loop_start=0)),
    "big": rt.route_of("VOICE_PLAY", sound(60)),
    "long": rt.route_of("SE_PLAY", sound(40, 2)),
}
LENGTHS = {"bgm": Fraction(100_000), "se": Fraction(2000), "loop": Fraction(4000), "big": Fraction(60_000)}
LENGTHS["long"] = Fraction(40_000)
ROUTES["mid"], LENGTHS["mid"] = rt.route_of("SE_PLAY", sound(12)), Fraction(12_000)
ROUTES["v45"], LENGTHS["v45"] = rt.route_of("VOICE_PLAY", sound(45)), Fraction(45_000)
ROUTES["v20"], LENGTHS["v20"] = rt.route_of("VOICE_PLAY", sound(20)), Fraction(20_000)
for _k in range(8):  # long voices of their own per channel (a voice played again shares its buffer: ruling LR-97)
    ROUTES[f"big{_k}"], LENGTHS[f"big{_k}"] = ROUTES["big"], LENGTHS["big"]


SIX_MIB = 6 << 20  # the clip region the allocator scenarios below were written for (ruling W4-R19's)


@pytest.fixture
def six_mib(monkeypatch: pytest.MonkeyPatch) -> None:
    """The mixer's clip allocator over 6 MiB, which four long voices fill: the scenarios test the allocator's and the
    plan's behaviour, whatever region the spec gives the runtime (ruling LR-161 raised it)."""
    first_fit = mx.FirstFit
    monkeypatch.setattr(mx, "FirstFit", lambda total=SIX_MIB, granule=mx.GRANULE: first_fit(total, granule))


def music(ch: int, asset: str = "bgm", fade: int = 0) -> ir.Op:
    return ir.op("MUS_PLAY", 1, ch=ch, asset=ir.AssetRef(asset), volume=256, fade=fade)


def stop(ch: int, fade: int) -> ir.Op:
    return ir.op("MUS_STOP", 2, ch=ch, fade=fade, flags=0, hold=0)


def se(ch: int, asset: str = "se", flags: int = 0) -> ir.Op:
    return ir.op("SE_PLAY", 3, ch=ch, asset=ir.AssetRef(asset), volume=256, pan=0, flags=flags)


def voice(ch: int, asset: str | None = None) -> ir.Op:
    """A voice's play on channel `ch`: by default a long voice of that channel's own (`big<ch>`)."""
    return ir.op("VOICE_PLAY", 4, ch=ch, asset=ir.AssetRef(asset or f"big{ch}"), volume=256, character=0)


def mix(*ops: tuple[int, ir.Op], skip: bool = False) -> mx.Mixer:
    """The mixer over one session of `ops` at their times (ms)."""
    m = mx.Mixer(ROUTES, LENGTHS, skip)
    m.session()
    for t, o in ops:
        m.step("main", o, t * 1000, t * 1000)
    m.close()
    return m


N = mx.STREAMS_MAX  # the decoders (runtime.audio.params.stream_decoders_max): the limit the cases fill


def test_a_stream_past_the_limit_stops_the_lowest_fade_tail() -> None:
    """INV-AUD-3: the limit's streams and one fading out; one more starts and the tail stops, recorded, no failure."""
    m = mix(*[(0, music(ch)) for ch in range(N)], (1, stop(N - 1, 2000)), (2, music(N)))
    assert m.failures == [] and m.peak["streams"] == N + 1 and m.peak["streams_playing"] == N
    assert [(d.family, d.channel, d.tail) for d in m.degrades] == [("music", N - 1, True)]


def test_a_stream_past_the_limit_playing_fails() -> None:
    """Seeded error (R15), INV-AUD-3: no fade tail to stop - the degrade rule would cut a playing stream (the lowest
    channel at equal gain), and in skip mode more than the limit is a failure itself."""
    over = [(0, music(ch)) for ch in range(N)] + [(1, se(0, "long"))]
    m = mix(*over)
    assert m.peak["streams_playing"] == N + 1 and len(m.failures) == 1 and "not a fade tail" in m.failures[0]
    assert [(d.family, d.channel, d.tail) for d in m.degrades] == [("music", 0, False)]
    s = mix(*over, skip=True)
    assert len(s.failures) == 1 and "skip mode" in s.failures[0] and not s.degrades
    # a fade tail collapses in skip mode: stopping one first leaves the limit's
    assert mix(*over[:N], (1, stop(0, 2000)), (2, se(0, "long")), skip=True).failures == []


def test_the_lowest_gain_is_a_fade_in_from_silence_before_a_full_one() -> None:
    full = [(0, music(ch)) for ch in range(N - 1)] + [(0, music(N - 1, fade=10_000))]
    m = mix(*full, (1, stop(1, 9000)), (1, se(0, "long")))
    assert [(d.channel, d.tail) for d in m.degrades] == [(N - 1, False)]  # gain 1/10 of full under the tail's 9/9


def test_sas_voices_beyond_the_firmwares_fail() -> None:
    """Seeded error (R15): sixteen stereo clips are 32 voices (two each), a seventeenth clip one too many."""
    routes = {**ROUTES, "st": rt.route_of("SE_PLAY", sound(2, 2))}
    m = mx.Mixer(routes, {**LENGTHS, "st": Fraction(2000)})
    m.session()
    for ch in range(8):
        m.step("main", se(ch, "st"), 0, 0)
        m.step("main", voice(ch, "st"), 0, 0)
    m.step("main", music(0), 0, 0)  # a stream needs no voice
    assert m.peak["sas_voices"] == 32 and m.failures == []
    m.step("main", se(8), 0, 0)
    assert len(m.failures) == 1 and "33 SAS voices" in m.failures[0]


def test_a_clip_the_allocator_cannot_place_fails() -> None:
    """Seeded error (R15): one long voice more at once than the clip region holds (each takes 1 512 000 bytes) fails."""
    big = ROUTES["big"].clip_bytes
    fit = mx.REGION // big
    held = [(0, voice(k)) for k in range(fit)]
    m = mix(*held, (0, voice(fit)))
    assert len(m.failures) == 1 and "clip allocator" in m.failures[0]
    assert m.peak["clip_bytes"] == fit * big
    assert mix(*held, (61_000, voice(fit))).failures == []  # the first ones ended: freed


def test_a_stereo_clip_takes_one_buffer_per_channel() -> None:
    """The critic's blind class R3 (record 220): a stereo clip plays on two SAS voices, each from its own buffer, so
    the clip region holds two of its buffers while it plays."""
    routes = {**ROUTES, "st": rt.route_of("SE_PLAY", sound(2, 2))}
    assert routes["st"].path == "clip" and routes["st"].channels == 2
    m = mx.Mixer(routes, {**LENGTHS, "st": Fraction(2000)}, False)
    m.session()
    m.step("main", se(0, "st"), 0, 0)
    peak = m.peak["clip_bytes"]
    m.close()
    assert peak == 2 * routes["st"].clip_bytes, f"R3: a stereo clip takes one buffer per channel, got {peak} bytes"


def test_a_one_shot_played_again_while_it_sounds_shares_its_buffer() -> None:
    """Ruling LR-97, as the runtime plays it (play_sound.c): a one-shot played again while an earlier play of it still
    sounds shares that play's buffer (its users counted, as a loop's plays do), on another channel and on its own
    channel, so the clip region holds one buffer; it goes when the last play ends (a seed: a buffer of its own for the
    second play, as before, takes two)."""
    m = mx.Mixer(ROUTES, LENGTHS, False)
    m.session()
    m.step("main", se(0), 0, 0)
    m.step("main", se(1), 100_000, 100_000)  # the first still sounds
    m.step("main", se(1), 200_000, 200_000)  # again on its own channel, replacing itself
    peak = m.peak["clip_bytes"]
    assert peak == ROUTES["se"].clip_bytes, f"a replayed one-shot shares its buffer, the region held {peak} bytes"
    assert m.failures == [] and m.clips.used == ROUTES["se"].clip_bytes
    m.step("main", ir.op("SE_STOP", 9, ch=0, fade=0), 300_000, 300_000)
    assert m.clips.used == ROUTES["se"].clip_bytes  # the play on channel 1 still reads it
    m.step("main", ir.op("SE_STOP", 9, ch=1, fade=0), 300_000, 300_000)
    assert m.clips.used == 0
    m.close()


def test_a_se_wait_on_a_loop_and_a_full_loop_pool_fail() -> None:
    """Seeded errors (R15): a SE_WAIT on a looping clip would wait forever; a second large loop over the loop pool,
    while one asset layered on four channels takes its buffer once (ruling W4-R7: shared, a reference count)."""
    wait = ir.op("SE_WAIT", 5, ch=0, fade=0)
    assert any("wait forever" in f for f in mix((0, se(0, "loop")), (1, wait)).failures)
    assert mix((0, se(0)), (3, wait)).failures == []
    big = rt.route_of("MUS_PLAY", sound(19, 2, loop_start=0))
    other = rt.route_of("MUS_PLAY", sound(18, 2, loop_start=0))
    m = mx.Mixer({**ROUTES, "bl": big, "b2": other}, LENGTHS)
    m.session()
    for ch in range(8, 12):
        m.step("main", music(ch, "bl"), 0, 0)
    assert m.failures == [] and m.peak["loop_pool_bytes"] == 2 * big.clip_bytes and m.peak["sas_voices"] == 8
    for ch in range(8, 11):  # three layers stop: the buffer stays for the fourth
        m.step("main", stop(ch, 0), 1000, 1000)
    m.step("main", music(4, "b2"), 1000, 1000)
    assert len(m.failures) == 1 and "loop pool" in m.failures[0]
    m.step("main", stop(11, 0), 2000, 2000)  # the last layer frees the buffer
    m.step("main", music(4, "b2"), 2000, 2000)
    assert len(m.failures) == 1 and m.loops.used == 2 * other.clip_bytes


def test_the_loop_pool_places_by_first_fit_as_the_runtime_does() -> None:
    """Ruling LR-34: the runtime's audio module places a looping clip's buffers in the loop pool by first fit in
    granules (one buffer per channel), so a freed buffer leaves a hole: a loop the pool's free bytes would hold fails
    where no free run holds it, and fits where one does (seeded error R15: a byte count would pass it)."""
    a, b, c = (rt.route_of("MUS_PLAY", sound(s, 1, loop_start=0)) for s in (15, 15, 20))
    assert {a.path, b.path, c.path} == {"clip"} and a.loops
    assert a.clip_bytes + c.clip_bytes <= mx.LOOP_POOL < a.clip_bytes + b.clip_bytes + c.clip_bytes
    m = mx.Mixer({**ROUTES, "a": a, "b": b, "c": c}, LENGTHS)
    m.session()
    m.step("main", music(8, "a"), 0, 0)
    m.step("main", music(9, "b"), 0, 0)
    m.step("main", stop(8, 0), 1000, 1000)  # a's buffer at the pool's start goes: b's stays above it
    assert m.loops.used == b.clip_bytes and m.failures == []
    m.step("main", music(10, "c"), 1000, 1000)
    assert len(m.failures) == 1 and "loop pool cannot place" in m.failures[0], "the loop pool is not first fit"
    m.step("main", stop(9, 0), 2000, 2000)
    m.step("main", music(10, "c"), 2000, 2000)
    assert len(m.failures) == 1 and m.peak["loop_pool_bytes"] == a.clip_bytes + b.clip_bytes


LOOPS = {**ROUTES, "sl": rt.route_of("MUS_PLAY", sound(10, 1, loop_start=0))}  # a short music loop: a clip


def volume(src: int, ch: int, level: int, ms: int) -> ir.Op:
    return ir.op("MUS_VOLUME", src, ch=ch, volume=level, time=ms)


def test_every_fade_in_of_a_clip_runs_on_the_attack() -> None:
    """INV-AUD-6 (ruling W4-R7; Check 3 item 7c, ruling LR-148): a clip's fade-in from silence runs on the ADSR attack
    (counted with its site), a steep one and one that steps of full / 64 per grain could finish alike; a stream ramps
    per sample; a play without a fade-in is no attack."""
    m = mx.Mixer(LOOPS, LENGTHS)
    m.session()
    m.step("main", music(8, "sl", fade=100), 0, 0)
    m.step("main", music(9, "sl", fade=2000), 0, 0)  # 86 grains for 256: within the step, on the attack too
    m.step("main", music(0, "bgm", fade=100), 0, 0)
    m.step("main", music(10, "sl"), 0, 0)
    assert len(m.attacks) == 2, "every fade-in of a clip runs on the attack, a slow one too (Check 3 item 7c)"
    assert m.failures == [] and m.instants == m.steeps == m.rises == []


def test_a_steep_rise_from_silence_of_a_playing_clip_is_stepped_and_counted_apart() -> None:
    """Ruling LR-13: the ADSR attack is a play's fade-in; a rise as steep from level 0 of a clip already playing is
    stepped by the runtime, counted apart with its site (a seed: the rule before it counted it as an attack)."""
    m = mx.Mixer(LOOPS, LENGTHS)
    m.session()
    m.step("main", music(8, "sl"), 0, 0)
    m.step("main", volume(11, 8, 0, 0), 1_000_000, 1_000_000)
    m.step("main", volume(12, 8, 256, 100), 2_000_000, 2_000_000)
    assert [s.src for s in m.rises] == [12] and m.attacks == [] and m.failures == []
    assert [s.src for s in m.instants] == [11]


def clip_volumes(skip: bool = False) -> mx.Mixer:
    """A short loop on a clip and the BGM on a stream, both at full volume, then volume changes: on the clip an
    instant one, a ramp steeper than the step, one its time allows and an instant one within the step; on the stream
    an instant one."""
    m = mx.Mixer(LOOPS, LENGTHS, skip)
    m.session()
    m.step("main", music(8, "sl"), 0, 0)
    m.step("main", music(0, "bgm"), 0, 0)
    for t, o in ((1000, volume(11, 8, 190, 0)), (2000, volume(12, 8, 114, 300)), (3000, volume(13, 8, 34, 1000))):
        m.step("main", o, t * 1000, t * 1000)
    m.step("main", volume(14, 8, 30, 0), 5_000_000, 5_000_000)
    m.step("main", volume(15, 0, 100, 0), 5_000_000, 5_000_000)
    return m


def test_a_clip_volume_change_keeps_its_time() -> None:
    """INV-AUD-6 (ruling W4-R8): on a clip an instant volume change applies at once and a ramp steeper than full / 64
    per grain steps once per grain by its own share, so both end on time, counted with their sites; a ramp its time
    allows and an instant change within the step step within it; a stream ramps per sample; skip mode keeps no change
    in time."""
    m = clip_volumes()
    assert m.failures == [] and m.attacks == []
    assert [s.src for s in m.instants] == [11] and [s.src for s in m.steeps] == [12]
    assert mx.sas_steps(-66, 0) == (1, Fraction(-66))  # at once, in the pickup's grain
    grains, step = mx.sas_steps(-76, 300_000)  # 300 ms: 13 grains of its own share, 5.8 levels each
    assert (grains, step) == (13, Fraction(-76, 13)) and (grains - 1) * mx.GRAIN_US < 300_000 < grains * mx.GRAIN_US
    assert abs(mx.sas_steps(-80, 1_000_000)[1]) * params.RUNTIME_AUDIO_PARAMS_SAS_VOLUME_STEP_DEN <= mx.FULL
    s = clip_volumes(skip=True)
    assert s.failures == [] and s.instants == s.steeps == []


def test_clip_volume_steps_that_end_late_miss_or_break_the_step_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seeded errors (R15) of INV-AUD-6's promises: the steps of the rule before W4-R8 (the step for every change)
    stretch the instant change and end the steep ramp late; steps rounded to whole levels miss their volume; steps
    that apply every change at once break the step of the ramp whose time allows it."""

    def capped(delta: int, time: int) -> tuple[int, Fraction]:
        grains = max(1, math.ceil(time / mx.GRAIN_US), math.ceil(Fraction(abs(delta) * mx.STEP_DEN, mx.FULL)))
        return grains, Fraction(delta, grains)

    monkeypatch.setattr(mx, "sas_steps", capped)
    late = clip_volumes().failures
    assert len(late) == 2 and all("would end late" in f for f in late)
    assert "17 grains for a time of 1" in late[0] and "19 grains for a time of 13" in late[1]

    def rounded(delta: int, time: int) -> tuple[int, Fraction]:
        grains = max(1, math.ceil(time / mx.GRAIN_US))
        return grains, Fraction(int(delta / grains))

    monkeypatch.setattr(mx, "sas_steps", rounded)
    missed = clip_volumes().failures
    assert len(missed) == 2 and all("would not reach its volume" in f for f in missed)
    monkeypatch.setattr(mx, "sas_steps", lambda delta, time: (1, Fraction(delta)))
    loud = clip_volumes().failures
    assert len(loud) == 1 and "though its time allows it" in loud[0] and "-80" in loud[0]


def test_the_planning_run_feeds_the_mixer_and_skip_mode_plays_no_voice(six_mib: None) -> None:
    """The planning run's steps reach the mixer (`cli.route.feed`); a skip-mode run plays no voice."""
    body = (
        *(x for k in range(4) for x in (voice(k), ir.op("WAIT", 6 + k, time=1000, flags=0))),
        voice(4),
        ir.op("END", 12),
    )
    units = {"main": ir.Unit("main", "0123456789abcdef", body)}
    pace = tl.Pacing(dict(LENGTHS), Fraction(45))
    normal = mx.Mixer(ROUTES, LENGTHS)
    ctl.planning_run(units, pace, {}, {}, None, normal)
    assert normal.sessions == 1 and any("clip allocator" in f for f in normal.failures)
    skipped = mx.Mixer(ROUTES, LENGTHS, skip=True)
    cli_route.skip_run(units, pace, {}, {}, 1, skipped)
    assert skipped.failures == [] and skipped.peak["sas_voices"] == 0


def test_a_movie_decodes_its_stream_after_its_lead_and_skip_mode_skips_one_it_may() -> None:
    movie = ir.op("MOVIE", 9, asset=ir.AssetRef("mv"), skip=int(g.MovieSkip.ALWAYS), lead=500, tail=0)
    routes = {**ROUTES, "mv": rt.route_of("MOVIE", sound(0))}
    m = mx.Mixer(routes, {**LENGTHS, "mv": Fraction(10_000)})
    m.session()
    for ch in range(N):
        m.step("main", music(ch), 0, 0)
    m.step("main", movie, 0, 0)
    assert m.peak["streams"] == N + 1 and any("not a fade tail" in f for f in m.failures)
    s = mx.Mixer(routes, {**LENGTHS, "mv": Fraction(10_000)}, skip=True)
    s.session()
    s.step("main", movie, 0, 0)
    assert s.peak["streams"] == 0


def preload_of(asset: str) -> ir.Op:
    return ir.op("PRELOAD", None, asset=ir.AssetRef(asset), deadline=100, flags=int(g.PreloadFlags.PIN_UNTIL_USED))


def test_a_clip_is_resident_from_its_preload_which_its_play_takes(six_mib: None) -> None:
    """Pass 9: a clip's PRELOAD allocates its buffer, its play takes that buffer; so a preload too early is seen by the
    clip allocator (a seed: a sound effect preloaded while two long voices fill the allocator fails at its PRELOAD,
    where preloaded at their end it fits)."""
    four = [(0, voice(k)) for k in range(4)]
    m = mix(*four, (61_000, preload_of("v45")), (61_000, voice(4, "v45")))
    assert m.failures == [] and m.peak["clip_bytes"] == 4 * ROUTES["big"].clip_bytes
    m = mix(*four, (10, preload_of("v45")), (61_000, voice(4, "v45")))
    assert len(m.failures) == 1 and "clip allocator" in m.failures[0]
    m = mix((0, preload_of("se")), (0, preload_of("se")), (5, se(0)))
    assert m.clips.used == 0 and m.peak["clip_bytes"] == ROUTES["se"].clip_bytes  # one clip, preloaded twice
    m = mix((0, preload_of("loop")), (5, se(0, "loop")))
    assert m.failures == [] and m.peak["loop_pool_bytes"] == ROUTES["loop"].clip_bytes and m.loops.used == 0
    m = mix((0, preload_of("se")))  # loaded and never played: the session's end frees it
    assert m.clips.used == 0 and m.loaded == {}


def test_a_preload_of_a_clip_a_play_holds_keeps_its_buffer_past_the_play() -> None:
    m = mx.Mixer(ROUTES, LENGTHS)
    m.session()
    m.step("main", se(0), 0, 0)
    m.step("main", preload_of("se"), 1000, 1000)
    m.step("main", se(0, "se"), 2500, 2500)  # the first play ended at 2000 ms; its buffer was kept for this one
    assert m.failures == [] and len(m.playing[("se", 0)].buffers) == 1 and m.loaded == {} and m.keep == {}


def release_of(asset: str) -> ir.Op:
    return ir.op("PRELOAD", None, asset=ir.AssetRef(asset), deadline=0, flags=int(g.PreloadFlags.RELEASE))


def test_a_release_frees_a_load_its_play_has_not_taken() -> None:
    """Ruling W4-R16 S2: `PRELOAD asset, 0, release` frees the buffer (or the loop pool's) a pinned load holds unused;
    after a play took it, it frees nothing."""
    m = mx.Mixer(ROUTES, LENGTHS)
    m.session()
    m.step("main", preload_of("se"), 0, 0)
    m.step("main", preload_of("loop"), 0, 0)
    assert m.clips.used == ROUTES["se"].clip_bytes and m.loops.used == ROUTES["loop"].clip_bytes
    m.step("main", release_of("se"), 10, 10)
    m.step("main", release_of("loop"), 10, 10)
    assert m.clips.used == 0 and m.loops.used == 0 and m.loaded == {} and m.reserved == set()
    m.step("main", preload_of("se"), 20, 20)
    m.step("main", se(0), 30, 30)
    m.step("main", release_of("se"), 40, 40)  # the play holds it: nothing to free
    assert m.clips.used == ROUTES["se"].clip_bytes and m.failures == []


def test_with_room_a_clip_preload_that_finds_none_is_listed_not_failed(six_mib: None) -> None:
    """Ruling W4-R16 S3: pass 9's planning run (`room`) lists a clip PRELOAD without room (unit, body index) and loads
    nothing, so the plan leaves it out; the build's own run fails on it (the seed: four long voices fill the region)."""
    m = mx.Mixer(ROUTES, LENGTHS, room=True)
    m.session()
    for k in range(4):
        m.step("main", voice(k), 0, 0, k)
    m.step("main", preload_of("v45"), 10, 10, 5)
    m.step("main", voice(4, "v45"), 61_000_000, 61_000_000, 6)
    m.close()
    assert m.no_room == [("main", 5)] and m.failures == []
    plain = mix(*[(0, voice(k)) for k in range(4)], (10, preload_of("v45")), (61_000, voice(4, "v45")))
    assert plain.no_room == [] and len(plain.failures) == 1


def test_with_room_a_load_without_room_waits_and_loads_where_its_unit_finds_room_again(six_mib: None) -> None:
    """Ruling LR-154 (room-aware clip PRELOADs): with `room`, a clip PRELOAD without room waits; at a later audio op of
    its unit before its play, once a play has ended and left the region room, it loads there (`room_at`: the op's index
    and the time since its PRELOAD), so the plan places the PRELOAD there; a load whose play comes first, or that only
    a callee's op would find room for, stays left out (its play a short use)."""
    m = mx.Mixer(ROUTES, LENGTHS, room=True)
    m.session()
    for k in range(4):
        m.step("main", voice(k), 0, 0, k)  # four long voices fill the region until 60 s
    m.step("main", preload_of("v45"), 10_000, 10_000, 5)
    m.step("sub", se(0), 61_000_000, 61_000_000, 2)  # another unit's op: not where this PRELOAD can go
    m.step("main", se(0), 61_500_000, 61_500_000, 7)
    m.step("main", voice(4, "v45"), 62_000_000, 62_000_000, 8)
    m.close()
    assert m.no_room == [("main", 5)] and m.failures == []
    assert m.room_at == {("main", 5, "v45"): (7, 61_490_000)}, "a waiting load loads where its unit finds room"
    m = mx.Mixer(ROUTES, LENGTHS, room=True)
    m.session()
    for k in range(4):
        m.step("main", voice(k), 0, 0, k)
    m.step("main", preload_of("v45"), 10_000, 10_000, 5)
    m.step("main", voice(4, "v45"), 61_000_000, 61_000_000, 6)  # its play comes first: no room found for the load
    m.close()
    assert m.room_at == {} and m.no_room == [("main", 5)]


def test_with_room_a_play_takes_the_buffers_of_loads_not_yet_played_the_last_first(six_mib: None) -> None:
    """Ruling W4-R16 S3: a load has room only where it leaves an earlier play its own; with `room`, a play that finds
    none takes the buffers of the loads not yet played, the last loaded first, each listed (the plan leaves them out);
    the build's own run fails at that play (the seed)."""
    ops = (*((0, voice(k)) for k in range(3)), (0, preload_of("v45")), (10, preload_of("mid")),
           (20, voice(3, "v20")))  # fmt: skip
    m = mx.Mixer(ROUTES, LENGTHS, room=True)
    m.session()
    for k, (t, o) in enumerate(ops):
        m.step("main", o, t * 1000, t * 1000, k)
    m.close()
    assert m.failures == [] and m.no_room == [("main", 4)]  # the last load gave way, the earlier one was enough
    plain = mix(*ops)
    assert len(plain.failures) == 1 and "clip allocator" in plain.failures[0]


def test_a_streams_header_and_index_are_bounded_from_its_samples() -> None:
    """Ruling LR-34: the runtime's decoder slot holds a stream's header and frame index; `meta_bytes` bounds them from
    its samples, at least what the encoder writes (the frames of the delay, the samples and a frame of padding)."""
    from utsusemi.gen import formats as gf

    for samples in (1, 1152, 44100 * 60, 44100 * 600 + 7):
        frames = -(-(gf.ASSET_STREAM_LAME_DELAY_SAMPLES + samples) // 1152) + 1
        index = 4 * -(-frames // gf.ASSET_STREAM_INDEX_EVERY_FRAMES) + -(-frames // 8)
        assert rt.meta_bytes(samples) == gf.AssetStream.FORMAT.size + index
    assert rt.meta_bytes(44100 * 600) > rt.meta_bytes(44100 * 60)  # ten minutes: about 6 KB


def test_the_clip_loads_in_use_are_counted_as_the_runtimes_entries_hold_them() -> None:
    """The runtime holds a load entry per clip load (a PRELOAD's load no play took, a one-shot play's buffers, a
    looping clip's pool buffers shared by its plays); a preload of a load already made, or of a clip a play holds,
    takes none."""
    m = mix((0, preload_of("se")), (0, preload_of("se")), (0, preload_of("mid")), (0, preload_of("loop")))
    assert m.peak["clip_loads"] == 3
    m = mix((0, se(0, "loop")), (0, se(1, "loop")), (0, se(2)), (0, preload_of("se")), (0, voice(0, "v20")))
    assert m.peak["clip_loads"] == 3  # one loop pool load for both plays, the SE's (kept by its preload), the voice's


def test_a_stream_over_the_decoder_slot_and_clip_loads_over_the_entries_fail(tmp_path: object) -> None:
    """Ruling LR-34: a stream's header and frame index must fit the runtime's decoder slot (stream_meta_bytes); the clip
    loads in use at once must fit the runtime's load entries (runtime.audio.params.clip_tags). Each check named
    by its own failure (R15: a stream of half an hour, a peak one above the entries)."""
    from pathlib import Path

    assert isinstance(tmp_path, Path)
    routes = {"ten": rt.route_of("MUS_PLAY", sound(590)), "long": rt.route_of("MUS_PLAY", sound(1800))}
    normal, skip = mx.Mixer(routes, {}), mx.Mixer(routes, {}, skip=True)
    doc, bad = cli_route.finish(tmp_path, routes, normal, skip)
    assert (
        doc["streams_over_meta_slot"] == 1 and doc["stream_meta_bytes"] == params.RUNTIME_AUDIO_PARAMS_STREAM_META_BYTES
    )
    assert len(bad) == 1 and "decoder slot" in bad[0] and "stream_meta_bytes" in bad[0]
    entries = params.RUNTIME_AUDIO_PARAMS_CLIP_TAGS
    assert doc["clip_load_entries"] == entries == 128
    skip.peak["clip_loads"] = entries + 1
    _, bad = cli_route.finish(tmp_path, {"ten": routes["ten"]}, normal, skip)
    assert bad == [
        f"route: {entries + 1} clip loads in use at once (skip mode), above the runtime's {entries} load "
        f"entries (runtime.audio.params.clip_tags)"
    ]
