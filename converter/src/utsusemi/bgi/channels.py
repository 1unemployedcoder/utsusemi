# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: audio.md section 3 (a sound is stored mono where its channels are equal), ADR-0023.
"""The channel measurement of the copy's sounds (`utsusemi channels`): for every BW sound of the inventory, whether its
two channels are equal and how many sample frames its decode gives, the inputs of pass 7 (`ir.route`: a sound is stored
mono where they are, audio.md section 3; a clip's buffer holds the samples the encoder stores, which are the decode's,
ruling LR-85: the decode can give more than the header's frame count).

Each sound is decoded by ffmpeg (the pinned tool, `common.run`) to 16-bit PCM, as the back end decodes it
(`bgi.sources`); its channels are equal when no sample differs or the side signal's power lies at least
`converter.psp.params.mono_side_db_max` dB below the mid signal's (a one-channel sound is equal by itself). The
measurements are kept per archive with the archive's SHA-256 (the inventory's), so a run reuses those of every archive
whose SHA-256 is unchanged (a kept measurement without the decoded length is measured again)."""

from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import common
from ..common import jsonout
from ..gen import params as gp
from . import sound
from .arc import Archive, Entry
from .layers import unwrap

# the back end's decode of a sound (`bgi.sources`): the samples it gives are the ones the encoder stores
FFMPEG_PCM = ("-nostdin", "-v", "error", "-threads", "1", "-f", "ogg", "-i", "pipe:0", "-f", "s16le", "-acodec",
              "pcm_s16le", "pipe:1")  # fmt: skip


class ChannelsError(common.ConverterError):
    """A sound the measurement cannot decode, or a measurement file it cannot read."""


@dataclass(frozen=True)
class Measure:
    """One sound's channels: their count, the largest sample difference, the side signal's level below the mid one
    (dB; None where no sample differs), whether they are equal and the sample frames its decode gives (see the module
    text)."""

    channels: int
    max_diff: int
    side_db: float | None
    equal: bool
    frames: int

    def as_json(self) -> common.JsonObject:
        return {
            "channels": self.channels,
            "max_diff": self.max_diff,
            "side_db": self.side_db,
            "equal": self.equal,
            "frames": self.frames,
        }


def judge(pcm: np.ndarray) -> Measure:
    """The measure of interleaved 16-bit PCM of shape (samples, channels)."""
    x = pcm.astype(np.int64)
    if x.shape[1] == 1:
        return Measure(1, 0, None, True, x.shape[0])
    d = x[:, 0] - x[:, 1]
    mx = int(np.abs(d).max()) if len(d) else 0
    side = float((d.astype(np.float64) ** 2).mean()) if len(d) else 0.0
    mid = float(((x[:, 0] + x[:, 1]).astype(np.float64) ** 2).mean()) if len(d) else 0.0
    db = None if side == 0 else (10 * math.log10(side / mid) if mid else 0.0)
    equal = mx == 0 or (db is not None and db <= gp.CONVERTER_PSP_PARAMS_MONO_SIDE_DB_MAX)
    return Measure(x.shape[1], mx, None if db is None else round(db, 1), equal, x.shape[0])


def _measure(job: tuple[Archive, Entry]) -> tuple[str, Measure]:
    a, e = job
    data, _, _ = unwrap(a.read(e))
    h, ogg = sound.ogg_payload(data)
    p = common.run("ffmpeg", list(FFMPEG_PCM), input=ogg)
    if p.returncode != 0:
        raise ChannelsError(f"a sound of archive {common.fnv1a64(a.path.name.encode()):016x}: ffmpeg failed")
    return e.name, judge(np.frombuffer(p.stdout, dtype=np.int16).reshape(-1, h.channels))


def measure(game: Path, inventory: common.JsonObject, cache: Path, workers: int | None = None) -> dict[str, Measure]:
    """'archive/name' -> the measure of every BW sound of the copy (see the module text); `cache` is read where it
    exists and written with every measure."""
    sha = {jsonout.text(a["name"]): a.get("sha256") for a in jsonout.objs(inventory["archives"])}
    try:
        old = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else {}
    except (OSError, ValueError) as exc:
        raise ChannelsError(f"{cache}: not a channel measurement ({exc})") from exc
    out: dict[str, Measure] = {}
    todo: dict[str, list[str]] = defaultdict(list)
    for e in jsonout.objs(inventory["entries"]):
        if e.get("format") != "bw":
            continue
        a, name = jsonout.text(e["archive"]), jsonout.text(e["name"])
        hit = old.get(a, {})
        m = hit.get("entries", {}).get(name) if hit.get("sha256") == sha.get(a) else None
        if m is not None and "frames" in m:
            out[f"{a}/{name}"] = Measure(
                int(m["channels"]), int(m["max_diff"]), m["side_db"], bool(m["equal"]), int(m["frames"])
            )
        else:
            todo[a].append(name)
    for a_name, names in sorted(todo.items()):
        with Archive(game / a_name) as arc:
            want = set(names)
            jobs = [(arc, e) for e in arc.entries if e.name in want]
            with ThreadPoolExecutor(workers or max(4, os.cpu_count() or 8)) as ex:
                for name, r in ex.map(_measure, jobs):
                    out[f"{a_name}/{name}"] = r
    by: dict[str, dict[str, object]] = {}
    for k in sorted(out):
        a, n = k.split("/", 1)
        got = by.setdefault(a, {"sha256": sha.get(a), "entries": {}})["entries"]
        assert isinstance(got, dict)
        got[n] = out[k].as_json()
    cache.write_text(json.dumps(by, sort_keys=True), encoding="utf-8")
    return out
