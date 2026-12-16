# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the formats of `bgi.arc`, `bgi.layers`, `bgi.picture`, `bgi.bfmovie`, `bgi.sound`, `bgi.movie`
# (their sources in their headers); ADR-0035, ruling LR-144 and video.md section 1 (a movie cropped to its band,
# stretched or fitted with bars); the profile's hints table (the copy each shown picture comes from, ADR-0088).
"""The copies' assets decoded for the back end (`psp.package.Sources`): by source key, a picture from the copy the
profile's hints table names (the EN copy's where its row says so, ADR-0088; else the JP copy's), a frame sequence's
frames with its rate, a sound's PCM (the Ogg Vorbis stream inside its BW container decoded by ffmpeg at its pin, at
its own rate) with its loop start, a movie's screen frames (ffmpeg at its pin, one thread, by its aspect
(`movie_filter`): the band of `converter.psp.params.movie_crop_rows` rows from the row the owner chose (the frame's
middle by default) scaled to the screen, the whole frame stretched to it, or the whole frame scaled to
`movie_fit_width` columns with black bars: ADR-0035, ruling LR-144, video.md section 1) and its audio at its own rate.
Picklable (the back end's workers each open the archives they read)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt

from .. import common
from ..common import ConverterError
from ..gen import params
from ..gen import vram as gv

if TYPE_CHECKING:
    from ..ir.plan import Aspect

Bytes = npt.NDArray[np.uint8]
Pcm = npt.NDArray[np.int16]
SCREEN = (gv.SCREEN[0], gv.SCREEN[1])
CROP_ROWS = params.CONVERTER_PSP_PARAMS_MOVIE_CROP_ROWS
FIT_WIDTH = params.CONVERTER_PSP_PARAMS_MOVIE_FIT_WIDTH


class SourcesError(ConverterError):
    """A source key the copies do not hold, or a sound or movie ffmpeg does not decode."""


def movie_filter(aspect: Aspect) -> str:
    """The ffmpeg filter that makes a movie's screen frames from its source frames by `aspect` (`ir.plan.Aspect`, its
    mode checked by the plan): a crop keeps CROP_ROWS rows from its band's first row (None: the middle, as ffmpeg rounds
    it down to the chroma grid) and scales them to the screen; a stretch scales the whole frame to the screen; a fit
    scales it to FIT_WIDTH columns, centred on black."""
    w, h = SCREEN
    if aspect.mode == "fit":
        return f"scale={FIT_WIDTH}:{h}:flags=lanczos,pad={w}:{h}:{(w - FIT_WIDTH) // 2}:0:black"
    if aspect.mode == "stretch":
        return f"scale={w}:{h}:flags=lanczos"
    top = f"(ih-{CROP_ROWS})/2" if aspect.band is None else str(aspect.band)
    return f"crop=iw:{CROP_ROWS}:0:{top},scale={w}:{h}:flags=lanczos"


@dataclass(frozen=True)
class Row:
    """Where an entry lies: its archive, index, lookup group and name (lower case), its stored offset and size, and a
    frame sequence's rate."""

    archive: str
    index: int
    group: str
    name: str
    offset: int = 0
    size: int = 0
    fps: int = 0


@dataclass(frozen=True)
class Copies:
    """The JP and EN copies' folders and entries (see the module text); `en_shown` the key hashes whose picture the
    port shows from the EN copy; `fingerprint` (`psp.package.Sources`) the SHA-256 of those key hashes with each one's
    EN entry content (a source key names the JP content only)."""

    jp: Path
    en: Path
    jp_rows: dict[str, Row]
    en_rows: dict[tuple[str, str], Row]
    en_shown: frozenset[str] = field(default_factory=frozenset)
    fingerprint: str = ""

    @classmethod
    def read(cls, copies: tuple[Path, Path], inventories: tuple[Path, Path], profile: Path) -> Copies:
        """The copies and their inventories' entries.csv, the profile folder's hints table."""
        import json

        from ..common import jsonout

        jp: dict[str, Row] = {}
        en: dict[tuple[str, str], Row] = {}
        en_content: dict[tuple[str, str], str] = {}
        for which, path in zip(("jp", "en"), inventories, strict=True):
            with path.open(encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    if not r.get("key"):
                        continue
                    row = Row(
                        r["archive"],
                        int(r["index"]),
                        r["group"],
                        r["name"].lower(),
                        int(r["offset"] or 0),
                        int(r["stored_size"] or 0),
                        int(r["fps"] or 0) if r["category"] == "frame_sequence" else 0,
                    )
                    if which == "jp":
                        jp[r["key"]] = row
                    else:
                        en[(row.group, row.name)] = row
                        en_content[(row.group, row.name)] = r["content_sha256"]
        doc = jsonout.obj(json.loads((profile / "hints.json").read_text(encoding="ascii")))
        shown = frozenset(str(r[0]) for r in jsonout.items(doc["rows"]) if isinstance(r, list) and r[1] == "en")
        hashes = {f"{common.fnv1a64(k.encode('ascii')):016x}": row for k, row in jp.items()}
        lines = sorted(f"{h} {en_content.get((hashes[h].group, hashes[h].name), '')}" for h in shown if h in hashes)
        return cls(copies[0], copies[1], jp, en, shown, common.sha256_hex("\n".join(lines).encode("ascii")))

    # ---- entries ------------------------------------------------------------------------------------------------

    def _row(self, key: str) -> Row:
        row = self.jp_rows.get(key)
        if row is None:
            raise SourcesError(f"source {common.fnv1a64(key.encode('ascii')):016x} is no entry of the JP copy")
        return row

    def _read(self, key: str, en: bool = False) -> bytes:
        from .arc import Archive
        from .layers import unwrap

        row, copy = self._row(key), self.jp
        if en:
            other = self.en_rows.get((row.group, row.name))
            if other is None:
                raise SourcesError(f"source {common.fnv1a64(key.encode('ascii')):016x} has no EN entry")
            row, copy = other, self.en
        with Archive(copy / row.archive) as a:
            data, _, _ = unwrap(a.read(a.entries[row.index]))
        return data

    # ---- psp.package.Sources ------------------------------------------------------------------------------------

    def picture(self, key: str) -> Bytes:
        from . import picture

        en = f"{common.fnv1a64(key.encode('ascii')):016x}" in self.en_shown
        rgba: Bytes = picture.decode(self._read(key, en)).rgba
        return rgba

    def picture_en(self, key: str) -> Bytes:
        from . import picture

        rgba: Bytes = picture.decode(self._read(key, True)).rgba
        return rgba

    def frames(self, key: str) -> tuple[list[Bytes], int]:
        from . import bfmovie

        return [np.ascontiguousarray(f) for f in bfmovie.frames(self._read(key))], self._row(key).fps

    def sound(self, key: str) -> tuple[Pcm, int, int | None]:
        from . import sound

        h, ogg = sound.ogg_payload(self._read(key))
        pcm = _ffmpeg_pcm(["-f", "ogg", "-i", "pipe:0"], h.channels, ogg)
        return pcm, h.rate, h.loop_start if h.loop_flag else None

    def movie(self, key: str, aspect: Aspect, y4m: Path) -> tuple[int, tuple[int, int]]:
        w, h = SCREEN
        vf = movie_filter(aspect)
        args = ["-i", self._url(key), "-an", "-vf", vf, "-pix_fmt", "yuv420p", "-f", "yuv4mpegpipe", str(y4m)]
        p = common.run("ffmpeg", ["-nostdin", "-v", "error", "-threads", "1", "-filter_threads", "1", "-y", *args])
        if p.returncode != 0 or not y4m.is_file():
            raise SourcesError(f"ffmpeg made no screen frames: {p.stderr.decode('utf-8', 'replace')[:200]}")
        return _y4m(y4m, w * h * 3 // 2)

    def movie_audio(self, key: str) -> tuple[Pcm, int]:
        import io
        import wave

        p = common.run("ffmpeg", ["-nostdin", "-v", "error", "-threads", "1", "-i", self._url(key), "-vn", "-f", "wav",
                                  "-acodec", "pcm_s16le", "pipe:1"])  # fmt: skip
        if p.returncode != 0:
            raise SourcesError(f"ffmpeg decoded no movie audio: {p.stderr.decode('utf-8', 'replace')[:200]}")
        with wave.open(io.BytesIO(p.stdout)) as w:  # at its own rate: the encoder resamples (`psp.pcm`)
            frames, channels, rate = w.readframes(w.getnframes()), w.getnchannels(), w.getframerate()
        pcm: Pcm = np.frombuffer(frames, dtype="<i2").reshape(-1, channels).astype(np.int16)
        return pcm, rate

    def _url(self, key: str) -> str:
        from .movie import subfile

        row = self._row(key)
        return subfile(self.jp / row.archive, row.offset, row.size)


def _ffmpeg_pcm(inputs: list[str], channels: int, data: bytes) -> Pcm:
    p = common.run(
        "ffmpeg",
        ["-nostdin", "-v", "error", "-threads", "1", *inputs, "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"],
        input=data,
    )
    if p.returncode != 0:
        raise SourcesError(f"ffmpeg decoded no PCM: {p.stderr.decode('utf-8', 'replace')[:200]}")
    pcm: Pcm = np.frombuffer(p.stdout, dtype="<i2").reshape(-1, channels).astype(np.int16)
    return pcm


def _y4m(path: Path, frame_bytes: int) -> tuple[int, tuple[int, int]]:
    """The frames of a YUV4MPEG2 file of one frame size (each `FRAME\\n` and its planes) and its rate (the header's
    `F<num>:<den>`: the source's own, video.md section 1)."""
    with path.open("rb") as f:
        header = f.readline()
    size = path.stat().st_size - len(header)
    count, rest = divmod(size, len(b"FRAME\n") + frame_bytes)
    rate = next((w[1:].split(b":") for w in header.split() if w.startswith(b"F")), None)
    if rest or rate is None or len(rate) != 2:
        raise SourcesError("a YUV4MPEG2 file whose frames carry parameters or whose rate is not given")
    return count, (int(rate[0]), int(rate[1]))
