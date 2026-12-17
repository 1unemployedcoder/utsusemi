# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The asset key of every asset a scenario command names (reconciliation.md R-26, ADR-0090, INV-DATA-7), by the
measured lookup rule (`assets`, the game profile's `archives.py`): a command's program loads a name through an
archive pattern, so the name resolves in that pattern's lookup group to the entry the engine loads, whose source
key the copy's inventory gave (`entries.csv`: the groups and the key of every entry; a shadowed entry has no
key). A movie is named by the archive that holds it (the five movie archives hold one movie each), so it
resolves to that archive's movie entry. Converter-made assets get derived keys (`<kind>:<parameters>:<source
keys>`, formats.toml `[key.asset]`). A name that resolves to nothing fails the conversion with the site.

The voice's character (the index into the runtime's per-character mute table, `VOICE_PLAY.character`) is the
rank of the voice's prefix (the inventory's voice subcategory) among the copy's voice prefixes, sorted: the
table itself is package data the back end writes from the same list.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from ..common import ConverterError, fnv1a64, name_hash
from ..ir.model import AssetRef
from .assets import KEY

# what each command's program loads a name through (the profile's archive patterns, our class names)
PICTURE, SE, VOICE, MUSIC, SCENARIO = (
    "data02xxx.arc",
    "data03xxx.arc",
    "data04xxx.arc",
    "data05xxx.arc",
    "data01xxx.arc",
)
CLASSES = {PICTURE: "picture", SE: "se", VOICE: "voice", MUSIC: "music", SCENARIO: "scenario", "movie": "movie"}


class ResolveError(ConverterError):
    """An operand that names no asset the engine would load, or an inventory that cannot serve the lookup."""


@dataclass(frozen=True)
class Entry:
    """One loaded entry of the inventory: its archive, name, lookup groups, category, subcategory, key, for a
    picture its size in source pixels (0 otherwise), for a sound its sample frames and rate (0 otherwise; a frame
    sequence's frames: its pictures, which the working set holds while it runs, `ir.residency`), for a
    movie its play length in ms (0 otherwise), for a frame sequence its rate in frames per second (0 otherwise: the
    BF_Movie header's, which the game's procedure makes its frame lengths from, census
    e015f21ba7b8b23e:1158, :1214-1223), for a sound its channels and whether it loops from its loop
    start (sample frames) to its end (the BW header's loop flag and start, `bgi.sound`), and for a picture its bits
    per pixel (24: no alpha channel)."""

    archive: str
    name: str
    groups: tuple[str, ...]
    category: str
    subcategory: str
    key: str
    width: int = 0
    height: int = 0
    frames: int = 0
    rate: int = 0
    movie_ms: Fraction = Fraction(0)
    fps: int = 0
    channels: int = 0
    loop: bool = False
    loop_start: int = 0
    bpp: int = 0  # a picture's bits per pixel (24: no alpha channel; 0 otherwise)


# The copy's speakers (its config's per-speaker voice buttons, ruling LR-286 (c)): per speaker, in its buttons' order,
# the prefixes of the voice names it speaks, each as (its length, the name hash of the prefix): game identifiers, which
# the profile keeps as hashes.
Speakers = tuple[tuple[tuple[int, str], ...], ...]


@dataclass(frozen=True)
class Resolver:
    """(group, lower-case name) -> the loaded entry; archive -> its movie entry; the copy's speakers (`Speakers`);
    the movie archives a copy's script names by another archive's name (`movie_aliases`: the name hash of the archive
    a movie operand names -> the name hash of the archive that holds the movie, a game profile's copy facts)."""

    by_name: Mapping[tuple[str, str], Entry]
    movies: Mapping[str, Entry]
    speakers: Speakers
    by_key: Mapping[str, Entry]
    movie_aliases: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def build(cls, entries: Iterable[Entry], speakers: Speakers, movie_aliases: Mapping[str, str] = {}) -> Resolver:
        by_name: dict[tuple[str, str], Entry] = {}
        movies: dict[str, list[Entry]] = {}
        for e in entries:
            if not KEY.match(e.key):
                raise ResolveError(f"inventory key {e.key!r} of {e.archive} is not a source key")
            for g in e.groups:
                k = (g.lower(), e.name.lower())
                if k in by_name and by_name[k] != e:
                    raise ResolveError(f"two loaded entries for one name in group {g} ({e.archive})")
                by_name[k] = e
            if e.category == "movie":
                movies.setdefault(e.archive.lower(), []).append(e)
        if any(len(v) != 1 for v in movies.values()):
            raise ResolveError("a movie archive holds other than one movie")
        by_key = {e.key: e for e in by_name.values()}
        return cls(by_name, {a: v[0] for a, v in movies.items()}, tuple(speakers), by_key, dict(movie_aliases))

    def entry(self, group: str, name: str, site: str) -> Entry:
        e = self.by_name.get((group.lower(), name.lower()))
        if e is None:
            raise ResolveError(f"{site}: a {CLASSES.get(group, group)} operand names no entry the engine loads")
        return e

    def asset(self, group: str, name: str, site: str) -> AssetRef:
        """The source asset a name resolves to under a pattern (`PICTURE`, `SE`, `VOICE`, `MUSIC`)."""
        return AssetRef(self.entry(group, name, site).key)

    def size(self, ref: AssetRef) -> tuple[int, int]:
        """A source picture's size in source pixels."""
        e = self.by_key.get(ref.identity)
        if e is None or not e.width or not e.height:
            raise ResolveError(f"{ref.identity} is not a picture with a size")
        return e.width, e.height

    def by_hash(self, key_hash: int) -> AssetRef | None:
        """The source asset whose key's FNV-1a 64 is `key_hash` (a game profile names a file so), or None."""
        return next((AssetRef(k) for k in self.by_key if fnv1a64(k.encode()) == key_hash), None)

    def movie(self, archive: str, site: str) -> AssetRef:
        """The movie a load names by its archive, or by an archive `movie_aliases` sends to the one that holds it."""
        e = self.movies.get(archive.lower())
        alias = self.movie_aliases.get(name_hash(archive))
        if e is None and alias is not None:
            e = next((m for a, m in self.movies.items() if name_hash(a) == alias), None)
        if e is None:
            raise ResolveError(f"{site}: a movie operand names no movie archive")
        return AssetRef(e.key)

    def character(self, voice: AssetRef) -> int:
        """`VOICE_PLAY.character`: the voice's speaker, the first of the copy's lists holding a prefix of its name
        (case alike, as the copy compares them upper-cased), else one past the speakers (no speaker: never muted)."""
        e = self.by_key.get(voice.identity)
        if e is None or e.category != "voice":
            raise ResolveError(f"{voice.identity} is not a voice")
        for k, prefixes in enumerate(self.speakers):
            if any(name_hash(e.name[:n]) == h for n, h in prefixes if len(e.name) >= n):
                return k
        return len(self.speakers)


def derived(kind: str, params: str, *sources: AssetRef) -> AssetRef:
    """A converter-made asset's key: `<kind>:<parameters>:<source keys>` (formats.toml `[key.asset]`)."""
    return AssetRef(f"{kind}:{params}:{','.join(s.identity for s in sources)}")


def read_inventory(path: Path, speakers: Speakers, movie_aliases: Mapping[str, str] = {}) -> Resolver:
    """The resolver of a copy's inventory (`entries.csv`; only the loaded entries, those with a key) with the copy's
    speakers and its movie aliases (`Resolver`)."""
    if not path.is_file():
        raise ResolveError(f"no inventory at {path}")
    with path.open(newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r.get("key")]
    return Resolver.build(
        (
            Entry(
                r["archive"],
                r["name"],
                tuple(r["group"].split("+")),
                r["category"],
                r["subcategory"],
                r["key"],
                int(r["width"] or 0),
                int(r["height"] or 0),
                int(r["frames"] or 0) if r["rate"] or r["category"] == "frame_sequence" else 0,
                int(r["rate"] or 0),
                Fraction(r["duration_s"]) * 1000 if r["category"] == "movie" and r["duration_s"] else Fraction(0),
                int(r.get("fps") or 0) if r["category"] == "frame_sequence" else 0,
                int(r.get("channels") or 0) if r["rate"] else 0,
                bool(r["rate"]) and r.get("loop_flag") == "1",
                int(r.get("loop_start") or 0) if r["rate"] and r.get("loop_flag") == "1" else 0,
                int(r.get("bpp") or 0) if r["width"] else 0,
            )
            for r in rows
        ),
        speakers,
        movie_aliases,
    )


def rates(res: Resolver) -> dict[str, int]:
    """Each frame sequence's rate in frames per second by asset identity (the timeline's pacing: a BG_SEQ's frames
    fall due at its anchor plus floor(k x 1000 / fps) ms, ruling W3-R59)."""
    return {e.key: e.fps for e in res.by_key.values() if e.fps}


def lengths(res: Resolver) -> dict[str, Fraction]:
    """Each sound's and movie's play length in ms by asset identity (a sound's sample frames / rate, a movie's
    container duration; the timeline's pacing)."""
    out = {e.key: Fraction(e.frames * 1000, e.rate) for e in res.by_key.values() if e.rate}
    out.update({e.key: e.movie_ms for e in res.movies.values() if e.movie_ms})
    return out
