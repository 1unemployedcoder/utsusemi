# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; the published profile's hashes and counts only.
"""tools/data_facts.py's picture counts, which need no copy of the game: what the design cites of them
(`[s1:facts.json#pictures...]`) is what the repository's own pictures.json gives. The owner's choices live only in that
table's rows (ADR-0088), and align reads them back from it, so one lost or turned over in a merge would be taken as his:
the gate tells it here by the cited counts, data-check by align's comparison with hints.json and the same citations."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from utsusemi.bgi import profile
from utsusemi.bgi.picture_choices import CLASS, DECIDED, REVIEW, SOURCE
from utsusemi.bgi.profile_schema import picture_source, validate_pictures

import data_facts
from lintkit.core import ROOT
from lintkit.doc_rules import S1_CITE, S1_VALUES


def cited() -> dict[str, str]:
    """The picture counts the design cites by their fields; one field cited with two values fails."""
    out: dict[str, str] = {}
    for doc in sorted((ROOT / "docs" / "design").rglob("*.md")):
        for m in S1_CITE.finditer(doc.read_text(encoding="utf-8")):
            if m.group(1).startswith("facts.json#pictures."):
                for field, value in S1_VALUES.findall(m.group(1)):
                    assert out.setdefault(field, value) == value, (doc.name, field)
    return out


def counts() -> dict[str, str]:
    """The same fields of `data_facts`, as a citation writes them."""
    facts = data_facts._pictures()
    return {f"pictures.{category}.{k}": str(v) for category, d in facts.items() for k, v in d.items()}


def test_the_design_cites_the_profiles_own_picture_counts() -> None:
    said, held = cited(), counts()
    assert {"pictures.total.decided_owner", "pictures.total.source_en"} <= set(said)
    assert {k: held.get(k) for k in said} == said


@pytest.mark.parametrize("copy", ["en", "jp"])
@pytest.mark.parametrize("change", ["flipped", "dropped"])
def test_an_owners_choice_flipped_or_dropped_moves_a_cited_count(
    change: str, copy: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = json.loads((profile.PROFILE_DIR / "pictures.json").read_text(encoding="ascii"))
    row = next(r for r in doc["rows"] if r[DECIDED] == "owner" and r[SOURCE] == copy)
    if change == "flipped":
        row[SOURCE] = "jp" if copy == "en" else "en"
    else:
        row[SOURCE], row[DECIDED] = picture_source(row[CLASS], row[REVIEW]), None
    assert validate_pictures(doc) == []  # a table its schema takes: nothing but the counts tells it here
    (tmp_path / "pictures.json").write_text(profile.dumps(doc), encoding="ascii")
    monkeypatch.setattr(data_facts, "PROFILE", tmp_path / "alignment")
    said, held = cited(), counts()
    assert {k for k in said if held.get(k) != said[k]}
