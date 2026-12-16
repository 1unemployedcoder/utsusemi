# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (recipes made of numbers; the converter's own sources copied and changed).
"""The incremental cache's keys (`psp.package.keys`) on a copy of the converter's own sources: a change to every
function of a pass that does not take part in an asset's encoding keeps every heavy kind's key (the audio cache
survives a change to the timeline, the layout, the cost, the preload plan, the scale, the lowering or the bytecode);
a change the encoding reaches changes its kind's key and no other's (the VAG encoder's C source, the clip record, the
routing's loop alignment, the texture encoder, the MP3 encoder, the front end's picture decoder)."""

from __future__ import annotations

import ast
import json
import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from utsusemi.bgi.sources import Copies
from utsusemi.common import codedigest, fnv1a64
from utsusemi.ir import plan as pl
from utsusemi.ir import route as rt
from utsusemi.psp import package as pg

ROUTE = rt.Route("VOICE_PLAY", "clip", "adpcm", 1, 4410, False, rt.clip_bytes(4410))
STREAM = rt.Route("BGM_PLAY", "stream", "mp3", 2, 44100, True)
ASSETS = {
    "clip": pl.Asset("src:a/b:0123456789abcdef", "voice", "clip", route=ROUTE, length_us=100_000),
    "picture": pl.Asset("src:c/d:0123456789abcdef", "bg", "picture", picture=pl.Picture("src:c/d:0", Fraction(1))),
    "stream": pl.Asset("src:e/f:0123456789abcdef", "music", "stream", route=STREAM, length_us=1_000_000),
    "movie": pl.Asset("src:g/h:0123456789abcdef", "movie", "movie", movie=pl.Movie(pl.Aspect(), "audio::src:g/h")),
}
UNRELATED = ("ir/cost.py", "ir/layout.py", "ir/timeline.py", "ir/preload.py", "ir/scale.py", "bgi/lower.py",
             "psp/bytecode.py")  # fmt: skip


@pytest.fixture
def sources(tmp_path: Path) -> Path:
    """A copy of the converter's code (not its data tables) and its setup.py (the extensions' build flags)."""
    shutil.copytree(
        codedigest.PACKAGE_DIR,
        tmp_path / "src" / "utsusemi",
        ignore=shutil.ignore_patterns("__pycache__", "*.so", "*.json"),
    )
    shutil.copy(codedigest.PACKAGE_DIR.parents[1] / "setup.py", tmp_path / "setup.py")
    return tmp_path / "src" / "utsusemi"


def _keys(root: Path) -> dict[str, str]:
    got = pg.keys(list(ASSETS.values()), Copies(Path(), Path(), {}, {}), root)
    return {kind: got[a.identity] for kind, a in ASSETS.items()}


def _touch(path: Path, names: tuple[str, ...] = ()) -> None:
    """Every function of the module (or of the top-level definitions `names`), methods included, given one more
    statement."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and (not names or node.name in names):
            for n in ast.walk(node):
                if isinstance(n, ast.FunctionDef):
                    n.body.append(ast.parse("_probe = 0").body[0])
    path.write_text(ast.unparse(tree), encoding="utf-8")


def test_a_change_to_a_pass_that_does_not_encode_an_asset_keeps_every_key(sources: Path) -> None:
    before = _keys(sources)
    for f in UNRELATED:
        _touch(sources / f)
    after = _keys(sources)
    changed = sorted(k for k in before if before[k] != after[k])
    assert not changed, f"a change to {', '.join(UNRELATED)} changed the cache keys of {changed}"


@pytest.mark.parametrize(
    ("file", "names", "kinds"),
    [
        ("psp/_native.c", (), {"clip"}),
        ("psp/records.py", ("clip",), {"clip"}),
        ("ir/route.py", ("align",), {"clip"}),
        ("psp/texture.py", (), {"picture"}),
        ("psp/mp3.py", (), {"stream"}),
        ("psp/psmf.py", (), {"movie"}),
        ("bgi/picture.py", ("decode",), {"clip", "picture", "stream", "movie"}),  # the sources' class is reached whole
    ],
)
def test_a_change_the_encoding_reaches_changes_its_kinds_key(
    sources: Path, file: str, names: tuple[str, ...], kinds: set[str]
) -> None:
    before = _keys(sources)
    if file.endswith(".c"):
        (sources / file).write_text((sources / file).read_text(encoding="utf-8") + "/* changed */\n", encoding="utf-8")
    else:
        _touch(sources / file, names)
    after = _keys(sources)
    changed = {k for k in before if before[k] != after[k]}
    assert changed == kinds, f"a change to {file} changed the keys of {sorted(changed)}, not of {sorted(kinds)}"


def _copies(tmp: Path, shown: str, content: dict[str, str]) -> str:
    """The fingerprint of synthetic copies: two pictures, `shown` ("en" or "jp") the copy picture a is shown from,
    `content` each picture's EN entry content."""
    head = "key,archive,index,group,name,offset,stored_size,fps,category,content_sha256\n"
    rows = {n: f"src:arc/{n}:{i:016x},arc,{i},g,{n},0,0,0,picture," for i, n in enumerate(("pic-a", "pic-b"))}
    (tmp / "jp.csv").write_text(head + "".join(r + "0" * 64 + "\n" for r in rows.values()), encoding="utf-8")
    (tmp / "en.csv").write_text(head + "".join(rows[n] + content[n] + "\n" for n in rows), encoding="utf-8")
    key = f"{fnv1a64(b'src:arc/pic-a:0000000000000000'):016x}"
    (tmp / "hints.json").write_text(json.dumps({"rows": [[key, shown]]}), encoding="ascii")
    return Copies.read((tmp, tmp), (tmp / "jp.csv", tmp / "en.csv"), tmp).fingerprint


def test_the_copies_fingerprint_follows_the_pictures_shown_from_the_en_copy(tmp_path: Path) -> None:
    """A source key names the JP content only: the EN copy a picture is shown from (the profile's hints table) and that
    entry's content are the fingerprint's, every other EN entry is not."""
    base = _copies(tmp_path, "en", {"pic-a": "1" * 64, "pic-b": "2" * 64})
    assert _copies(tmp_path, "en", {"pic-a": "1" * 64, "pic-b": "3" * 64}) == base  # an EN entry not shown
    assert _copies(tmp_path, "en", {"pic-a": "4" * 64, "pic-b": "2" * 64}) != base  # the shown entry's content
    assert _copies(tmp_path, "jp", {"pic-a": "1" * 64, "pic-b": "2" * 64}) != base  # shown from the JP copy instead
