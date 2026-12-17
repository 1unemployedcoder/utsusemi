# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/shipmeasured.py's table in the game profile (ruling LR-366): measured.json is declared shipmeasured's
(utsusemi.bgi.profile_schema.TABLES), so its --check is the table's one check and align neither compares nor removes
it; declared another writer's, the tool refuses before it reads MEASURED or writes anything (exit 1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from utsusemi.bgi import profile, profile_schema

import shipmeasured as sm


def test_it_writes_only_the_table_declared_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert profile_schema.owned(profile_schema.SHIPMEASURED, (sm.FILE,)) == []
    monkeypatch.setattr(profile, "PROFILE_DIR", tmp_path / "profile")
    tables = dict(profile_schema.TABLES)
    tables[sm.FILE] = profile_schema.Table(profile_schema.validate_measured, profile_schema.ALIGN)
    monkeypatch.setattr(profile_schema, "TABLES", tables)
    assert sm.main([str(tmp_path / "none.json")]) == 1  # refused before the missing input (3) is looked at
    assert "measured.json: its declared writer is align, not shipmeasured" in capsys.readouterr().err
    assert not (tmp_path / "profile").exists()
