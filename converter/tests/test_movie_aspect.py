# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (frames drawn by the pinned ffmpeg from its own test sources, numbers).
"""A movie's aspect (ADR-0035, ruling LR-144: the owner's decision of 2026-12-07, PLAN.md): the crop of the frame's
middle band by default, the owner's band, stretch or fit per movie at the framing review. The encoder's filter puts
the band where the recipe says (a synthetic 4:3 frame with marked top and bottom rows, through the pinned ffmpeg),
stretches the whole frame, or fits it with bars; the profile's framing.json carries the owner's aspect per movie
beside the cameras, validated (an aspect the encoder cannot make refused); the frame-review page lists the movies with
their frames and writes the aspect the owner approves, a camera decision keeping the movies and the other way round;
the preview frame comes from the movie's bytes in its archive."""

from __future__ import annotations

import csv
import json
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path

import numpy as np
import pytest

from test_review import get, post, shots_file
from utsusemi.bgi import decisions, movie
from utsusemi.bgi.profile_schema import validate_framing
from utsusemi.bgi.sources import movie_filter
from utsusemi.cli import review, review_movies
from utsusemi.common import key_hash, runner
from utsusemi.ir.framing import Camera
from utsusemi.ir.plan import Aspect

W, H = 480, 272  # the screen (spec/vram.toml meta.screen)
RED_ROWS = 120  # the synthetic frame's top rows (red) and bottom rows (blue), of 960
MOVIE = "src:m/v:" + "0" * 16
OTHER = "src:m/w:" + "1" * 16


def screen(aspect: Aspect) -> np.ndarray:
    """The screen frame the encoder's filter makes from a synthetic 1280 x 960 frame: grey, its top RED_ROWS rows red
    and its bottom RED_ROWS rows blue (RGB rows x columns x 3)."""
    src = (f"color=c=gray:s=1280x960:d=0.04:r=25,format=yuv420p,drawbox=x=0:y=0:w=1280:h={RED_ROWS}:c=red:t=fill,"
           f"drawbox=x=0:y={960 - RED_ROWS}:w=1280:h={RED_ROWS}:c=blue:t=fill")  # fmt: skip
    args = ["-nostdin", "-v", "error", "-f", "lavfi", "-i", src, "-frames:v", "1", "-vf", movie_filter(aspect),
            "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]  # fmt: skip
    out = runner.run("ffmpeg", args).stdout
    assert isinstance(out, bytes) and len(out) == W * H * 3
    return np.frombuffer(out, dtype=np.uint8).reshape(H, W, 3)


def red(px: np.ndarray) -> bool:
    return bool(px[0] > 180 and px[1] < 80 and px[2] < 80)


def blue(px: np.ndarray) -> bool:
    return bool(px[2] > 180 and px[0] < 80 and px[1] < 80)


def test_the_encoders_filter_puts_the_band_where_the_recipe_says_stretches_or_fits() -> None:
    """The middle band (rows 116..840) holds neither marked strip; the band from row 0 shows the red strip at the top
    (120 of its 725 rows, 45 screen rows) and no blue; the last band (row 234: rows 234..958) the blue strip at the
    bottom and no red; a stretch shows both strips across the whole width; a fit both, with black bars at the sides
    (seeded: a filter that ignores the band, or crops the middle for a stretch, fails here)."""
    middle, top, last = screen(Aspect()), screen(Aspect("crop", 0)), screen(Aspect("crop", 234))
    assert not red(middle[2, W // 2]) and not blue(middle[H - 3, W // 2])
    assert red(top[2, W // 2]) and red(top[40, W // 2]) and not red(top[50, W // 2]) and not blue(top[H - 3, W // 2])
    assert blue(last[H - 3, W // 2]) and not red(last[2, W // 2])
    stretched = screen(Aspect("stretch"))
    assert red(stretched[2, 2]) and red(stretched[2, W - 3]) and blue(stretched[H - 3, W // 2])
    assert not red(stretched[40, W // 2])  # 120 of 960 rows: 34 screen rows
    fitted = screen(Aspect("fit"))
    assert red(fitted[2, W // 2]) and blue(fitted[H - 3, W // 2]) and fitted[H // 2, 10].max() < 20  # a black bar


def table(rows: Sequence[Sequence[object]]) -> dict[str, object]:
    return {"format": "utsusemi-framing/1", "columns": ["shot", "mode", "y", "y2", "time", "override"], "rows": [],
            "movies": {"columns": ["movie", "aspect", "band"], "rows": rows}}  # fmt: skip


def test_framing_json_carries_the_owners_aspect_per_movie_and_refuses_one_the_encoder_cannot_make(
    tmp_path: Path,
) -> None:
    """The movies table (ruling LR-144): per movie hash its mode and band; a table without it stays valid (none
    chosen); a band with a stretch, an odd or out-of-range band, an unknown mode, a name in place of a hash, or rows out
    of hash order are refused (seeded: each one alone)."""
    a, b = key_hash(MOVIE), key_hash(OTHER)
    good = table([[a, "crop", 40], [b, "stretch", None]] if a < b else [[b, "stretch", None], [a, "crop", 40]])
    assert validate_framing(good) == []
    no_movies = {k: v for k, v in table([]).items() if k != "movies"}
    assert validate_framing(no_movies) == []
    for bad in ([[a, "stretch", 40]], [[a, "crop", 41]], [[a, "crop", 236]], [[a, "zoom", None]], [["v", "fit", None]],
                [[max(a, b), "fit", None], [min(a, b), "fit", None]]):  # fmt: skip
        assert validate_framing(table(bad)) != [], bad
    decisions.write({}, tmp_path, movies={a: Aspect("crop", 40), b: Aspect("stretch")})
    assert decisions.read_movies(tmp_path) == {a: Aspect("crop", 40), b: Aspect("stretch")}
    assert decisions.read_full(tmp_path) == ({}, frozenset())
    with pytest.raises(decisions.DecisionsError):
        decisions.write({}, tmp_path, movies={a: Aspect("fit", 2)})
    assert decisions.read_movies(tmp_path) == {a: Aspect("crop", 40), b: Aspect("stretch")}  # the table stays
    assert decisions.read_movies(tmp_path / "none") == {}


@pytest.fixture
def server(tmp_path: Path) -> Iterator[tuple[str, review.Review, Path]]:
    root = tmp_path / "profile"
    root.mkdir()
    views = [review_movies.MovieView(key_hash(k), tmp_path / "x.arc", 0, 1, 20_000) for k in (MOVIE, OTHER)]
    asked: list[tuple[str, int]] = []

    def grab(m: review_movies.MovieView, at: int) -> bytes:
        asked.append((m.id, at))
        return b"\x89PNG synthetic"

    rv = review.Review(*review.read_shots(shots_file(tmp_path)), lambda _k: None, root, (views, grab))
    srv = review.serve(rv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}", rv, root
    finally:
        srv.shutdown()
        srv.server_close()
    assert asked == [(key_hash(MOVIE), 1500)]


def test_the_review_lists_the_movies_shows_their_frames_and_writes_the_aspect_approved(
    server: tuple[str, review.Review, Path],
) -> None:
    """The movies' tab: the listing (each movie's hash, length, decision; the geometry the page draws with), a frame
    at a moment, an aspect written into framing.json beside the cameras (a camera decision keeps the movies, a movie
    decision the cameras), a refused aspect leaving the table as it was, a POST without the token refused."""
    url, rv, root = server
    a = key_hash(MOVIE)
    code, page = get(url + "/")
    assert code == 200 and "Ролики".encode() in page and b"/api/movie" in page
    doc = json.loads(get(url + "/api/movies")[1])
    assert [m["id"] for m in doc["movies"]] == [a, key_hash(OTHER)]  # as the review was given them
    assert all(m["decision"] is None for m in doc["movies"]) and doc["done"] == 0
    assert (doc["preview"], doc["screen"], doc["crop_rows"], doc["band_max"], doc["middle"]) == (
        [480, 360],
        [480, 272],
        725,
        234,
        116,
    )
    code, png = get(url + f"/movie/{a}/1500.png")
    assert code == 200 and png.startswith(b"\x89PNG")
    assert get(url + f"/movie/{'2' * 16}/0.png")[0] == 404
    hdr = {"X-Token": rv.token}
    assert post(url + "/api/movie", {"movie": a, "mode": "crop", "band": 40}, {})[0] == 403
    code, reply = post(url + "/api/movie", {"movie": a, "mode": "crop", "band": 40}, hdr)
    assert code == 200 and reply["written"] == 1
    assert decisions.read_movies(root) == {a: Aspect("crop", 40)}
    group = {"decisions": [{"group": "00000000000000aa", "mode": "fixed", "y": 30}]}
    assert post(url + "/api/decide", group, hdr)[0] == 200
    assert decisions.read_movies(root) == {a: Aspect("crop", 40)}  # a camera decision keeps the movies
    assert post(url + "/api/movie", {"movie": a, "mode": "stretch", "band": None}, hdr)[0] == 200
    assert decisions.read(root) == {
        "0123456789abcdef-10": Camera("fixed", 30),
        "0123456789abcdef-10.1": Camera("fixed", 30),
    }  # and a movie decision the cameras
    refused = [
        {"movie": a, "mode": "stretch", "band": 2},
        {"movie": a, "mode": "crop", "band": 3},
        {"movie": "f" * 16, "mode": "fit", "band": None},
        {"movie": a, "mode": "crop", "band": "40"},
    ]
    for bad in refused:
        code, reply = post(url + "/api/movie", bad, hdr)
        assert code == 400, (bad, reply)
    assert decisions.read_movies(root) == {a: Aspect("stretch")}
    listed = json.loads(get(url + "/api/movies")[1])
    assert listed["done"] == 1 and {m["id"]: m["decision"] for m in listed["movies"]}[a] == {
        "mode": "stretch",
        "band": None,
    }


def test_the_review_reads_the_movies_of_the_jp_inventory(tmp_path: Path) -> None:
    """Only the rows of category movie with a key, each by its key's hash, its archive in the JP copy, its offset,
    size and length; in hash order."""
    inv = tmp_path / "entries.csv"
    cols = ["archive", "index", "name", "offset", "stored_size", "category", "duration_s", "key"]
    with inv.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerow(["m.arc", "0", "x", "64", "1000", "movie", "12.5", OTHER])
        w.writerow(["m.arc", "1", "y", "1064", "900", "movie", "3", MOVIE])
        w.writerow(["p.arc", "0", "z", "0", "10", "background", "", "src:p/z:" + "2" * 16])
        w.writerow(["m.arc", "2", "q", "0", "10", "movie", "1", ""])
    got = review_movies.read(tmp_path, inv)
    want = sorted(
        [
            review_movies.MovieView(key_hash(OTHER), tmp_path / "m.arc", 64, 1000, 12_500),
            review_movies.MovieView(key_hash(MOVIE), tmp_path / "m.arc", 1064, 900, 3000),
        ],
        key=lambda m: m.id,
    )
    assert got == want


def test_the_preview_frame_comes_from_the_movies_bytes_in_its_archive(tmp_path: Path) -> None:
    """`bgi.movie.frame_png` over a synthetic MPEG-1 program stream of 1 s stored at an offset inside a file: a PNG of
    the asked size at a moment inside it and at one past its end (its last second)."""
    mpg = tmp_path / "m.mpg"
    args = ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=1", "-c:v",
            "mpeg1video", "-f", "mpeg", str(mpg)]  # fmt: skip
    runner.run("ffmpeg", args)
    data = mpg.read_bytes()
    arc = tmp_path / "m.arc"
    arc.write_bytes(b"\0" * 100 + data + b"\0" * 50)
    for at in (500, 60_000):
        png = movie.frame_png(arc, 100, len(data), at, 120, 90)
        assert png.startswith(b"\x89PNG") and int.from_bytes(png[16:20], "big") == 120
        assert int.from_bytes(png[20:24], "big") == 90


def test_the_plan_takes_the_owners_aspect_by_the_movies_key_hash_and_counts_the_others_provisional() -> None:
    """`cli.plan`: framing.json names a movie by its key's hash; a movie it names gets that aspect, one it does not the
    middle band's crop and a place among the provisional movies (seeded: a lookup by the key itself, or every movie
    counted provisional)."""
    from fractions import Fraction

    from utsusemi.cli import plan as cp
    from utsusemi.ir import plan as pl
    from utsusemi.ir import route as rt

    routes = {k: rt.Route("MOVIE", "movie", "mp3", 2, 0, False) for k in (MOVIE, OTHER)}
    aspects = {key_hash(OTHER): Aspect("crop", 60)}
    sounds = pl.sounds(routes, lambda _: "x", cp.chosen(aspects), dict.fromkeys(routes, Fraction(1000)))
    got = {a.identity: a.movie.aspect for a in sounds if a.movie is not None}
    assert got == {MOVIE: Aspect(), OTHER: Aspect("crop", 60)}
    assert cp.unreviewed(sounds, aspects) == (MOVIE,)
