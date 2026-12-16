# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: audio.md sections 2, 3, 5 and 6 (layout R, the decoder limit and its degrade rule, routing, the
# clip allocator and the loop pool, ramps), script.md section 7 (audio in skip mode), spec/bytecode.toml (the audio
# ops' operands and docs), INV-AUD-3.
"""Pass 7, part two: the runtime's mixer simulated over every op of a timeline's sessions (docs/design/subsystems/
converter.md section 3; audio.md sections 2 and 5; INV-AUD-3; decision D7 of wave 4), on the routes of `route`.

What plays, per channel family (`music`, `se`, `voice`, the `movie`): `MUS_PLAY` starts its channel from silence over
its fade, or only ramps the volume of the asset already playing there (over `runtime.audio.params.same_asset_ramp_ms`);
a new asset replaces the channel's sound at once (the ops' docs name no fade of the replaced one), as a new `SE_PLAY`
or `VOICE_PLAY` replaces its channel's; `MUS_STOP` and `SE_STOP` fade their channel out over their fade (a fade tail:
the stream decodes, the clip's voice and buffer stay until its end); `MUS_VOLUME` ramps; a sound that does not loop
ends at its length; `VOICE_WAIT` stops its channel's voice at its wait's end; a `MOVIE` that plays decodes its own
stream for its length after its lead. In skip mode (script.md section 7) voices and the sound effects silent in skip
mode do not play, fades complete at once and a movie its skip rule lets skip does not play. A session's end stops
everything.

Checked at every op, ends before starts at one instant: the streams decoding (tails included); in normal play, when a
stream starts with `runtime.audio.params.stream_decoders_max` already decoding, the degrade rule stops the one with
the lowest current gain (ties: the family `music`, `se`, `movie` in that order, then the lowest channel), recorded with
its site - and where that stream is not a fade tail the rule would cut a sound at its playing volume, which INV-AUD-3
does not allow: a failure; in skip mode, which has no tails, more streams than the limit is a failure. The SAS voices
(a clip's channels, release tails included) against `runtime.snd.params.sas_voices`; every clip buffer allocated in
the clip allocator (first fit over `runtime.audio.params.clip_region_bytes` in granules of `clip_granule_bytes`: the
lowest free run of granules that holds it, ruling W4-R19) from its start to its end - an allocation that fails is a
failure (the build fails, ADR-0023's revisit) -, a looping clip's in the loop pool (`loop_pool_bytes`, first fit in the
same granules, as the runtime's audio module places it: ruling LR-34), one buffer per channel of the asset shared by
every voice playing it (ruling W4-R7); a `SE_WAIT` on a channel whose sound loops would wait forever: a failure
(audio.md section 4). The clip loads in use at once are counted as the runtime's load entries hold them (one each: a
load a `PRELOAD` made that no play took yet, a one-shot play's buffers, a looping clip's loop pool buffers;
`peak["clip_loads"]`, which `cli.route` bounds by the runtime's entries). A clip is resident from its load: its
`PRELOAD` (pass 9, flag `pin_until_used`) allocates its buffer, or its loop pool buffer for a looping clip, which its
play then takes (a `PRELOAD` of a clip a play still holds keeps that buffer past the play's end instead; a one-shot
played again while an earlier play of it still sounds shares that play's buffers, as the runtime does, ruling LR-97, and
they go when its last play ends), else from its start; a `PRELOAD` with `release` frees a load its play has not taken
(ruling W4-R16), as a session's end frees the loads it did not use. With `room` (pass 9's planning, ruling W4-R16 S3)
a clip's `PRELOAD` that finds no room is not a failure: it loads nothing and is listed (`no_room`: the unit and body
index), so the plan can leave it out; and a play that finds no room while loads not yet played hold buffers takes
theirs, the last loaded first, each such load listed too (a load has room only where it leaves an earlier play its own).
Such a load waits for room: at each later audio op of its `PRELOAD`'s unit before its play, it loads where the region
has room again (`room_at`: its `PRELOAD`'s unit, index and asset -> the body index there and the time since it, us), so
the plan can place the `PRELOAD` there instead (ruling LR-154: room-aware clip placement).
A SAS clip's volume (INV-AUD-6, audio.md section 6): a fade-out runs on the voice's ADSR release; a play's fade-in from
silence runs on the voice's ADSR attack (counted with its site, ruling W4-R7; Check 3 item 7c, ruling LR-148: every
fade-in, the owner heard the attack smoother than per-grain steps), where a rise as steep as steps of
`full / runtime.audio.params.sas_volume_step_den` per grain could not make from level 0 of a clip already playing is
stepped by the runtime (counted apart with its site, ruling LR-13); any other change steps once per grain by
its own share (`sas_steps`, ruling W4-R8): within that step where its time allows it, steeper where it does not - a
steep ramp, counted with its site - so it ends on time, and an instant change applies at once (counted with its site).
The steps of every such change are checked against INV-AUD-6's two promises: no more grains than its time spans (an
instant change: the one grain of its pickup) and, where its time allows it, no step beyond `full / step_den`; a change
that would end late or step beyond that is a failure. In skip mode, which keeps no fade in time, the steps are the
change."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction

from ..common import ConverterError, fnv1a64
from ..gen import ops as g
from ..gen import params
from . import model as ir
from .clock import us
from .route import Route

STREAMS_MAX = params.RUNTIME_AUDIO_PARAMS_STREAM_DECODERS_MAX
VOICES_MAX = params.RUNTIME_SND_PARAMS_SAS_VOICES
REGION = params.RUNTIME_AUDIO_PARAMS_CLIP_REGION_BYTES
GRANULE = params.RUNTIME_AUDIO_PARAMS_CLIP_GRANULE_BYTES
LOOP_POOL = params.RUNTIME_AUDIO_PARAMS_LOOP_POOL_BYTES
SAME_RAMP_US = params.RUNTIME_AUDIO_PARAMS_SAME_ASSET_RAMP_MS * 1000
GRAIN_US = Fraction(params.RUNTIME_AUDIO_PARAMS_GRAIN_SAMPLES * 1_000_000, params.RUNTIME_AUDIO_PARAMS_MIX_RATE_HZ)
STEP_DEN = params.RUNTIME_AUDIO_PARAMS_SAS_VOLUME_STEP_DEN  # a SAS volume steps at most full / this per grain
FULL = 256  # the `level` type's full volume
FAMILIES = ("music", "se", "movie", "voice")  # the degrade rule's tie order (streams: the first three)
AUDIO = frozenset({"MUS_PLAY", "MUS_STOP", "MUS_VOLUME", "SE_PLAY", "SE_STOP", "SE_WAIT", "VOICE_PLAY", "VOICE_STOP"})
OPS = AUDIO | {"VOICE_WAIT", "MOVIE", "PRELOAD"}  # a clip's PRELOAD allocates its buffer (pass 9)


class MixerError(ConverterError):
    """A buffer freed that the clip allocator did not hand out, or an allocation larger than the allocator."""


def granules(size: int, granule: int = GRANULE) -> int:
    """The granules a clip buffer of `size` bytes takes in the clip allocator (formats.toml `[asset.clip] granules`)."""
    return -(-size // granule)


class FirstFit:
    """The clip allocator (an accumulator): first fit over `total` bytes in granules of `granule` bytes; `alloc` hands
    out the lowest free run of granules that holds the size (its offset in bytes; None: none), `free` returns it,
    merged with its free neighbours."""

    def __init__(self, total: int = REGION, granule: int = GRANULE) -> None:
        self.granule = granule
        self.size = total // granule
        self.holes: list[tuple[int, int]] = [(0, self.size)]  # the free runs (first granule, granules), in order
        self.taken: dict[int, int] = {}  # offset (bytes) -> granules
        self.used = 0

    def alloc(self, size: int) -> int | None:
        n = granules(size, self.granule)
        if n > self.size:
            raise MixerError(f"a clip of {size} bytes is larger than the clip allocator")
        for k, (at, free) in enumerate(self.holes):
            if free >= n:
                if free == n:
                    del self.holes[k]
                else:
                    self.holes[k] = (at + n, free - n)
                self.taken[at * self.granule] = n
                self.used += n * self.granule
                return at * self.granule
        return None

    def free(self, offset: int) -> None:
        n = self.taken.pop(offset, None)
        if n is None:
            raise MixerError("a clip buffer freed twice")
        self.used -= n * self.granule
        at = offset // self.granule
        k = bisect_left(self.holes, (at, 0))
        if k < len(self.holes) and at + n == self.holes[k][0]:  # merge with the run after it
            n += self.holes.pop(k)[1]
        if k > 0 and self.holes[k - 1][0] + self.holes[k - 1][1] == at:  # and with the one before it
            at, n = self.holes[k - 1][0], self.holes[k - 1][1] + n
            k -= 1
            self.holes.pop(k)
        self.holes.insert(k, (at, n))


@dataclass(frozen=True, order=True)
class Site:
    """An op's site: its unit and source offset (-1: an op no source command made)."""

    unit: str
    src: int


class Playing:
    """A sound playing on a channel (an accumulator): its asset and route, its end (us; None: until stopped), its gain
    ramp (from (t0, g0) to (t1, g1)), whether it is a fade tail, its clip buffers and whether it holds its asset's
    loop pool buffer."""

    __slots__ = ("asset", "buffers", "end", "pool", "ramp", "route", "tail")

    def __init__(self, asset: str, route: Route, end: int | None, ramp: tuple[int, int, int, int]) -> None:
        self.asset = asset
        self.route = route
        self.end = end
        self.ramp = ramp
        self.tail = False
        self.buffers: list[int] = []
        self.pool = False

    def gain(self, t: int) -> Fraction:
        t0, g0, t1, g1 = self.ramp
        if t >= t1:
            return Fraction(g1)
        if t <= t0:
            return Fraction(g0)
        return g0 + Fraction((g1 - g0) * (t - t0), t1 - t0)

    @property
    def stream(self) -> bool:
        return self.route.path in ("stream", "movie")


@dataclass(frozen=True)
class Degrade:
    """A degrade-rule stop: the site of the stream that starts, the family and channel of the stream stopped and
    whether it was a fade tail."""

    site: Site
    family: str
    channel: int
    tail: bool


def sas_steps(delta: int, time: int) -> tuple[int, Fraction]:
    """The runtime's steps for a change of a playing SAS clip's volume by `delta` levels over `time` us that runs on
    no envelope (audio.md section 6, ruling W4-R8): the grains it steps in and its step per grain. An instant change
    applies at once (one step, in the grain that picks the command up); a ramp steps once per grain by its own share
    over the grains its time spans (rounded up), so it ends on time - within `full / STEP_DEN` per grain where its
    time allows it, steeper where it does not."""
    grains = max(1, math.ceil(time / GRAIN_US))
    return grains, Fraction(delta, grains)


class Mixer:
    """The simulation over a timeline's sessions (an accumulator; see the module text): `routes` and `lengths` (ms)
    by asset, `skip` whether the timeline runs in skip mode. Peaks, degrade stops and failures accumulate over every
    session."""

    def __init__(
        self, routes: Mapping[str, Route], lengths: Mapping[str, Fraction], skip: bool = False, room: bool = False
    ) -> None:
        self.routes = routes
        self.lengths = lengths
        self.skip = skip
        self.room = room
        self.no_room: list[tuple[str, int]] = []  # with `room`: the clip PRELOADs that found no room (unit, index)
        self._loads: dict[str, tuple[str, int]] = {}  # with `room`: each load not yet played, its PRELOAD (in order)
        self._load_t: dict[str, int] = {}  # with `room`: each load's time (us), from its PRELOAD
        self._waiting: dict[str, tuple[str, int, int]] = {}  # with `room`: a load without room, its PRELOAD and time
        self.room_at: dict[tuple[str, int, str], tuple[int, int]] = {}  # with `room`: where a waiting load found room
        self._index = -1
        self._t = 0
        self.playing: dict[tuple[str, int], Playing] = {}
        self.clips = FirstFit()
        self.loops = FirstFit(LOOP_POOL)  # the loop pool
        self.pooled: dict[str, list[int]] = {}  # per looping asset in the loop pool: its buffers (one per channel)
        self.shared: dict[str, int] = {}  # per looping asset in the loop pool: the voices sharing its buffer
        self.loaded: dict[str, list[int]] = {}  # per clip loaded by its PRELOAD and not yet played: its buffers
        self.reserved: set[str] = set()  # the looping clips loaded into the loop pool and not yet played
        self.keep: dict[str, tuple[str, int]] = {}  # the clips a PRELOAD keeps past the play holding them: its site
        self.attacks: list[Site] = []  # the fade-ins from silence a clip's ADSR attack runs (INV-AUD-6)
        self.rises: list[Site] = []  # steep rises from level 0 of a clip already playing, stepped (ruling LR-13)
        self.instants: list[Site] = []  # a clip's instant volume changes, applied at once (ruling W4-R8)
        self.steeps: list[Site] = []  # a clip's ramps stepping beyond full / STEP_DEN to end on time (ruling W4-R8)
        self.peak = {
            "streams": 0,
            "streams_playing": 0,
            "sas_voices": 0,
            "clip_bytes": 0,
            "loop_pool_bytes": 0,
            "clip_loads": 0,
        }
        self.degrades: list[Degrade] = []
        self.failures: list[str] = []
        self.sessions = 0
        self._site = Site("", -1)

    # ---- sessions and ops ------------------------------------------------------------------------------------------

    def session(self) -> None:
        """A new session: the previous one's sounds stop and its unused loads are freed."""
        for key in list(self.playing):
            self._remove(key)
        for buffers in self.loaded.values():
            for b in buffers:
                self.clips.free(b)
        self._loads, self._load_t, self._waiting = {}, {}, {}
        for a in self.reserved:
            self._unpool(a)
        self.loaded, self.reserved, self.keep = {}, set(), {}
        self.sessions += 1

    def step(self, unit: str, o: ir.Op, t: int, end: int, index: int = -1) -> None:
        """An audio op at virtual time `t` (us) whose wait ends at `end` (body item `index` of `unit`)."""
        if o.name not in OPS:
            return
        self._site = Site(unit, -1 if o.src is None else o.src)
        self._index, self._t = index, t
        self._expire(t)
        if o.name in ("MUS_PLAY", "SE_PLAY", "VOICE_PLAY") and isinstance(o["asset"], ir.AssetRef):
            self._waiting.pop(o["asset"].identity, None)  # its play reads it now (a short use)
        self._retry(unit, index, t)
        if o.name == "PRELOAD":
            self._preload(o)
            self._count_loads()
            return
        ch = _int(o["ch"]) if o.name != "MOVIE" else 0
        family = {"MUS": "music", "SE_": "se", "VOI": "voice", "MOV": "movie"}[o.name[:3]]
        key = (family, ch)
        cur = self.playing.get(key)
        if o.name in ("MUS_PLAY", "SE_PLAY", "VOICE_PLAY"):
            self._play(o, key, cur, t)
        elif o.name == "MUS_VOLUME" and cur is not None and not cur.tail:
            v, time = _int(o["volume"]), 0 if self.skip else us(_int(o["time"]))
            self._ramp(cur, (t, int(cur.gain(t)), t + time, v))
        elif o.name in ("MUS_STOP", "SE_STOP") and cur is not None and not cur.tail:
            fade = 0 if self.skip else us(_int(o["fade"]))
            if fade == 0:
                self._remove(key)
            else:
                cur.tail, cur.end = True, t + fade
                cur.ramp = (t, int(cur.gain(t)), t + fade, 0)
        elif o.name == "SE_WAIT" and cur is not None and not cur.tail and cur.end is None and not self.skip:
            self.failures.append(f"{self._where()}: SE_WAIT on a channel whose sound loops (it would wait forever)")
        elif o.name in ("VOICE_STOP", "VOICE_WAIT") and cur is not None:
            if o.name == "VOICE_STOP" or end <= t:
                self._remove(key)
            else:
                cur.end = min(cur.end if cur.end is not None else end, end)
        elif o.name == "MOVIE":
            self._movie(o, key, t)
        self._count_loads()

    def close(self) -> None:
        """The last session ends."""
        self.session()
        self.sessions -= 1

    # ---- playing -------------------------------------------------------------------------------------------------

    def _play(self, o: ir.Op, key: tuple[str, int], cur: Playing | None, t: int) -> None:
        asset = o["asset"]
        if not isinstance(asset, ir.AssetRef):
            return
        if self.skip and (o.name == "VOICE_PLAY" or (o.name == "SE_PLAY" and _flag(o) & g.SeFlags.SILENT_IN_SKIP)):
            return
        a = asset.identity
        v = _int(o["volume"])
        if o.name == "MUS_PLAY" and cur is not None and not cur.tail and cur.asset == a:
            self._ramp(cur, (t, int(cur.gain(t)), t + (0 if self.skip else SAME_RAMP_US), v))
            return
        r = self.routes[a]
        inherit: list[int] = []
        if cur is not None and cur.asset == a and r.path == "clip" and not r.loops:
            inherit, cur.buffers = cur.buffers, []  # replaced on its own channel: the new play takes its buffers
        if cur is not None:
            self._remove(key)
        fade = us(_int(o["fade"])) if o.name == "MUS_PLAY" and not self.skip else 0
        end = None if r.loops else t + us(self.lengths.get(a, Fraction(0)))
        p = Playing(a, r, end, (t, v, t, v))
        p.buffers.extend(inherit)
        if inherit:
            self.keep.pop(a, None)  # the play a PRELOAD kept the buffer for is this one
        if r.path == "clip" and not inherit and not self._allocate(p):
            return
        if fade:
            self._ramp(p, (t, 0, t + fade, v), start=True)
        self._start(key, p, t)

    def _movie(self, o: ir.Op, key: tuple[str, int], t: int) -> None:
        asset = o["asset"]
        if not isinstance(asset, ir.AssetRef) or (self.skip and _int(o["skip"]) == g.MovieSkip.ALWAYS):
            return
        start = t + us(_int(o["lead"]))
        p = Playing(asset.identity, self.routes[asset.identity], None, (start, 256, start, 256))
        p.end = start + us(self.lengths.get(asset.identity, Fraction(0)))
        if key in self.playing:
            self._remove(key)
        self._expire(start)
        self._start(key, p, start)

    def _ramp(self, p: Playing, ramp: tuple[int, int, int, int], start: bool = False) -> None:
        """A volume change of a playing sound (see the module text; `start`: a play's fade-in): a stream ramps per
        sample; a clip's play's fade-in from silence runs on its attack, any other change steps per grain by
        `sas_steps`, checked against INV-AUD-6 (a steep rise from level 0 of a clip already playing counted apart)."""
        p.ramp = ramp
        t0, g0, t1, g1 = ramp
        if self.skip or p.route.path != "clip" or g0 == g1:  # skip mode keeps no change in time (script.md section 7)
            return
        time, delta = t1 - t0, g1 - g0
        grains, step = sas_steps(delta, time)
        steep = abs(step) * STEP_DEN > FULL  # steps of the cap could not finish in the grains its time spans
        if start and g0 == 0 and time:
            self.attacks.append(self._site)
            return
        if steep and g0 == 0 and time:
            self.rises.append(self._site)
        elif steep:
            (self.steeps if time else self.instants).append(self._site)
        spans = max(1, math.ceil(time / GRAIN_US))  # the grains its time spans (an instant change: its pickup's)
        if grains > spans:
            self.failures.append(
                f"{self._where()}: a SAS clip's volume change of {delta} would end late: {grains} grains for a time "
                f"of {spans} (INV-AUD-6)"
            )
        elif grains * step != delta:
            self.failures.append(
                f"{self._where()}: a SAS clip's volume change of {delta} would not reach its volume ({grains} steps "
                f"of {float(step):.3g}; INV-AUD-6)"
            )
        elif steep and abs(delta) * STEP_DEN * GRAIN_US <= FULL * time:
            self.failures.append(
                f"{self._where()}: a SAS clip's volume ramp steps by more than full / {STEP_DEN} per grain though its "
                f"time allows it ({float(step):.3g}; INV-AUD-6)"
            )

    def _preload(self, o: ir.Op) -> None:
        """A `PRELOAD` of a clip (see the module text); of anything else, nothing here."""
        asset = o["asset"]
        if not isinstance(asset, ir.AssetRef):
            return
        a = asset.identity
        r = self.routes.get(a)
        if r is None or r.path != "clip" or self.skip:
            return
        if _flag(o) & g.PreloadFlags.RELEASE:
            self._release(a)
            return
        if r.loops:
            if a not in self.shared and a not in self.reserved:
                if not self._pool(a, r):
                    self._no_room(
                        f"the loop pool cannot place a preloaded looping clip of {r.clip_bytes} bytes a channel "
                        f"({self.loops.used} of {LOOP_POOL} in use)"
                    )
                    return
                self.reserved.add(a)
            return
        if a in self.loaded:
            return
        if any(x.asset == a and x.buffers for x in self.playing.values()):
            self.keep[a] = (self._site.unit, self._index)
            return
        got: list[int] = []
        for _ in range(r.channels):
            at = self.clips.alloc(r.clip_bytes)
            if at is None:
                for b in got:
                    self.clips.free(b)
                self._no_room(
                    f"the clip allocator cannot place a preloaded clip of {r.clip_bytes} bytes ({self.clips.used} of "
                    f"{REGION} in use)",
                    a,
                )
                return
            got.append(at)
        self._take(a, got, self._t)

    def _take(self, a: str, got: list[int], t: int) -> None:
        """A clip's load holds its buffers from its `PRELOAD` (at the current op) until its play."""
        self.peak["clip_bytes"] = max(self.peak["clip_bytes"], self.clips.used)
        self.loaded[a] = got
        self._loads[a] = (self._site.unit, self._index)
        self._load_t[a] = t

    def _no_room(self, why: str, asset: str | None = None) -> None:
        if self.room:
            self.no_room.append((self._site.unit, self._index))
            if asset is not None:
                self._waiting[asset] = (self._site.unit, self._index, self._t)
        else:
            self.failures.append(f"{self._where()}: {why}")

    def _retry(self, unit: str, index: int, t: int) -> None:
        """With `room`: each load waiting for room (see the module text) loads at this op of its `PRELOAD`'s unit
        where the clip region has room for it now."""
        for a, (u, i, t0) in list(self._waiting.items()):
            r = self.routes[a]
            if u != unit or index <= i:
                continue
            got = [b for b in (self.clips.alloc(r.clip_bytes) for _ in range(r.channels)) if b is not None]
            if len(got) < r.channels:
                for b in got:
                    self.clips.free(b)
                continue
            del self._waiting[a]
            self.room_at[(u, i, a)] = (index, t - t0)
            self._take(a, got, t)

    def _release(self, a: str) -> None:
        """A `PRELOAD` with `release`: the load of `a` its play has not taken is freed."""
        for b in self.loaded.pop(a, []):
            self.clips.free(b)
        self._loads.pop(a, None)
        self._waiting.pop(a, None)
        if a in self.reserved:
            self.reserved.discard(a)
            self._unpool(a)
        self.keep.pop(a, None)

    def _pool(self, a: str, r: Route) -> bool:
        """The loop pool buffers of looping clip `a` (one per channel), first fit; False (none taken) without room."""
        got: list[int] = []
        for _ in range(r.channels):
            at = self.loops.alloc(r.clip_bytes)
            if at is None:
                for b in got:
                    self.loops.free(b)
                return False
            got.append(at)
        self.pooled[a] = got
        self.peak["loop_pool_bytes"] = max(self.peak["loop_pool_bytes"], self.loops.used)
        return True

    def _unpool(self, a: str) -> None:
        for b in self.pooled.pop(a):
            self.loops.free(b)

    def _allocate(self, p: Playing) -> bool:
        if p.route.loops and p.asset in self.reserved:  # its preload took the loop pool buffer
            self.reserved.discard(p.asset)
            self.shared[p.asset] = self.shared.get(p.asset, 0) + 1
            p.pool = True
            return True
        if not p.route.loops and p.asset in self.loaded:  # its preload holds its buffers
            p.buffers.extend(self.loaded.pop(p.asset))
            self._loads.pop(p.asset, None)
            self._load_t.pop(p.asset, None)
            return True
        held = self._held(p.asset)
        if not p.route.loops and held:  # a play of it still sounds: its buffers are shared (ruling LR-97)
            p.buffers.extend(held)
            self.keep.pop(p.asset, None)  # the play a PRELOAD kept the buffer for is this one
            return True
        if p.route.loops:  # one loop pool buffer per channel of the asset, shared by the voices playing it
            if p.asset not in self.shared and not self._pool(p.asset, p.route):
                self.failures.append(
                    f"{self._where()}: the loop pool cannot place a looping clip of {p.route.clip_bytes} bytes a "
                    f"channel ({self.loops.used} of {LOOP_POOL} in use)"
                )
                return False
            self.shared[p.asset] = self.shared.get(p.asset, 0) + 1
            p.pool = True
            return True
        for _ in range(p.route.channels):
            at = self.clips.alloc(p.route.clip_bytes)
            while at is None and self.room and self._loads:  # the last load not yet played gives way, and waits
                last = next(reversed(self._loads))
                u, i = self._loads.pop(last)
                self.no_room.append((u, i))
                self._waiting[last] = (u, i, self._load_t.pop(last, 0))
                for b in self.loaded.pop(last):
                    self.clips.free(b)
                at = self.clips.alloc(p.route.clip_bytes)
            if at is None:
                for b in p.buffers:
                    self.clips.free(b)
                p.buffers.clear()
                self.failures.append(
                    f"{self._where()}: the clip allocator cannot place a clip of {p.route.clip_bytes} bytes "
                    f"({self.clips.used} of {REGION} in use)"
                )
                return False
            p.buffers.append(at)
        self.peak["clip_bytes"] = max(self.peak["clip_bytes"], self.clips.used)
        return True

    def _start(self, key: tuple[str, int], p: Playing, t: int) -> None:
        if p.stream:  # the demand before the degrade rule: the streams decoding, and those not fading out
            self.peak["streams"] = max(self.peak["streams"], self._streams() + 1)
            playing = sum(1 for x in self.playing.values() if x.stream and not x.tail) + 1
            self.peak["streams_playing"] = max(self.peak["streams_playing"], playing)
        if p.stream and self._streams() >= STREAMS_MAX:
            if self.skip:
                self.failures.append(f"{self._where()}: more than {STREAMS_MAX} streams in skip mode")
            else:
                self._degrade(t)
        self.playing[key] = p
        voices = sum(x.route.channels for x in self.playing.values() if x.route.path == "clip")
        self.peak["sas_voices"] = max(self.peak["sas_voices"], voices)
        if voices > VOICES_MAX:
            self.failures.append(f"{self._where()}: {voices} SAS voices, more than {VOICES_MAX}")

    def _degrade(self, t: int) -> None:
        """The degrade rule (see the module text): the stream with the lowest gain stops."""
        key = min(
            (k for k, x in self.playing.items() if x.stream),
            key=lambda k: (self.playing[k].gain(t), FAMILIES.index(k[0]), k[1]),
        )
        victim = self.playing[key]
        self.degrades.append(Degrade(self._site, key[0], key[1], victim.tail))
        if not victim.tail:
            self.failures.append(
                f"{self._where()}: a stream starts with {STREAMS_MAX} decoding and the degrade rule would stop "
                f"{key[0]} channel {key[1]}, which is not a fade tail (INV-AUD-3)"
            )
        self._remove(key)

    def _count_loads(self) -> None:
        """The clip loads in use, the runtime's entries (one each): a load a `PRELOAD` made and no play took yet, a
        one-shot play's buffers, a looping clip's loop pool buffers (shared by its plays)."""
        n = len(self.loaded) + len(self.pooled) + sum(1 for x in self.playing.values() if x.buffers)
        self.peak["clip_loads"] = max(self.peak["clip_loads"], n)

    def _streams(self) -> int:
        return sum(1 for x in self.playing.values() if x.stream)

    def _expire(self, t: int) -> None:
        for key in [k for k, x in self.playing.items() if x.end is not None and x.end <= t]:
            self._remove(key)

    def _held(self, asset: str) -> list[int]:
        """The buffers a play of one-shot `asset` still sounding holds (empty: none)."""
        return next((x.buffers for x in self.playing.values() if x.asset == asset and x.buffers), [])

    def _remove(self, key: tuple[str, int]) -> None:
        p = self.playing.pop(key)
        if not p.route.loops and self._held(p.asset):  # another play still sounds it: its buffers stay
            p.buffers.clear()
        if p.asset in self.keep and p.buffers and p.asset not in self.loaded:  # a PRELOAD keeps its buffer
            self._loads[p.asset] = self.keep.pop(p.asset)
            self._load_t[p.asset] = self._t
            self.loaded[p.asset] = list(p.buffers)
            p.buffers.clear()
        for b in p.buffers:
            self.clips.free(b)
        if p.pool:
            self.shared[p.asset] -= 1
            if not self.shared[p.asset]:
                del self.shared[p.asset]
                self._unpool(p.asset)

    def _where(self) -> str:
        return f"route: unit {fnv1a64(self._site.unit.lower().encode('ascii')):016x} site {self._site.src:#x}"


def _int(v: ir.Value) -> int:
    assert isinstance(v, int), v
    return v


def _flag(o: ir.Op) -> int:
    v = o["flags"]
    return v if isinstance(v, int) else 0
