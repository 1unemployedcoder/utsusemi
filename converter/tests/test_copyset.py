# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The conversion's mode told by the copies given and refused for a mixed or unknown copy (`utsusemi.bgi.copyset`,
ruling LR-336): synthetic copies only (`synthetic.write_copy`), a synthetic profile recording their scenario files."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

import synthetic
from utsusemi import cli
from utsusemi.bgi import census, copyset
from utsusemi.bgi.arc import build_archive
from utsusemi.common import name_hash


def _profile(root: Path, jp: Path, en: Path) -> Path:
    """A profile folder whose alignment tables record the synthetic copies' scenario files (as `utsusemi align` does:
    one table per file both copies hold, the JP copy's own files in the summary)."""
    sha = {
        label: {name_hash(n): hashlib.sha256(p).hexdigest() for _, n, p in census.scenario_entries(g)}
        for label, g in (("jp", jp), ("en", en))
    }
    (root / "alignment" / "en").mkdir(parents=True)
    for f in sorted(set(sha["jp"]) & set(sha["en"])):
        doc = {"file": f, "jp_sha256": sha["jp"][f], "en_sha256": sha["en"][f]}
        (root / "alignment" / "en" / f"{f}.json").write_text(json.dumps(doc), encoding="utf-8")
    only = sorted(set(sha["jp"]) - set(sha["en"]))
    summary = {"jp_only_files": only, "en_only_files": []}
    (root / "alignment" / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    return root


@pytest.fixture
def copies(tmp_path: Path) -> tuple[Path, Path, Path]:
    jp = synthetic.write_copy(tmp_path / "jp", "jp")
    en = synthetic.write_copy(tmp_path / "en", "en")
    return jp, en, _profile(tmp_path / "profile", jp, en)


def test_each_copy_is_told_by_its_scenario_files(copies: tuple[Path, Path, Path]) -> None:
    jp, en, prof = copies
    assert copyset.identify(jp, prof) == "jp", "the JP copy is not told as the JP copy"
    assert copyset.identify(en, prof) == "en", "the EN copy is not told as the EN copy"


def test_a_mixed_or_unknown_copy_is_refused(copies: tuple[Path, Path, Path], tmp_path: Path) -> None:
    jp, en, prof = copies
    mixed = tmp_path / "mixed"
    shutil.copytree(en, mixed)
    shutil.copyfile(jp / "data01001.arc", mixed / "data01001.arc")  # the EN copy with the JP copy's scenarios beside
    (mixed / "data01002.arc").write_bytes(build_archive([("sc_c", synthetic.scenario_file([("x", 0)], [], None))]))
    with pytest.raises(copyset.CopyError, match="not a copy this game profile knows"):
        copyset.identify(mixed, prof)
    other = tmp_path / "other"
    shutil.copytree(en, other)
    (other / "data01001.arc").write_bytes(build_archive([("sc_a", synthetic.scenario_file([("y", 0)], [], None))]))
    with pytest.raises(copyset.CopyError, match="1 of its 1 scenario files differ"):
        copyset.identify(other, prof)


def test_the_mode_is_the_set_of_copies_given() -> None:
    assert copyset.mode_of("en", None) is copyset.Mode.STEAM, "the EN copy alone is not the Steam mode"
    assert copyset.mode_of("jp", "en") is copyset.Mode.HD, "the JP copy with the EN copy is not the HD mode"
    for primary, second in (("jp", None), ("en", "jp"), ("en", "en"), ("jp", "jp")):
        with pytest.raises(copyset.CopyError):
            copyset.mode_of(primary, second)


def test_an_inventory_whose_pictures_are_not_the_copys_is_refused(tmp_path: Path) -> None:
    prof = tmp_path / "profile"
    prof.mkdir()
    digest = {"copies": {"en": {"sha256": "a" * 64, "counts": {}}, "jp": {"sha256": "b" * 64, "counts": {}}}}
    (prof / "decode.json").write_text(json.dumps(digest), encoding="ascii")
    inv = tmp_path / "inventory.json"
    inv.write_text(json.dumps({"decode": {"sha256": "a" * 64}}), encoding="utf-8")
    copyset.check_decode("en", inv, prof)
    with pytest.raises(copyset.CopyError, match="pictures decode to"):
        copyset.check_decode("jp", inv, prof)


def test_convert_takes_the_steam_modes_inputs_and_refuses_an_unknown_copy(
    capfd: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The EN copy alone is an argument set convert takes (the Steam mode, no usage error), and a copy the game
    profile does not know is refused by its hashes before any work."""
    game = synthetic.write_copy(tmp_path / "en", "en")  # synthetic: not the profile's copy
    argv = ["convert", "--game", str(game), "--census-dir", str(tmp_path), "--inventory", str(tmp_path / "e.csv")]
    argv += ["--channels", str(tmp_path / "c.json"), "--out", str(tmp_path / "out"), "--json"]
    assert cli.run(argv) == 1, "the Steam mode's inputs with an unknown copy are not refused as a failed check"
    doc = json.loads(capfd.readouterr().out)
    assert "not a copy this game profile knows" in doc["error"]["message"], doc
