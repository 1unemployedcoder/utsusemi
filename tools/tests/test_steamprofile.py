# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/steamprofile.py's tables in the game profile (ruling LR-366): framing-steam.json and hints-steam.json are
declared steamprofile's (utsusemi.bgi.profile_schema.TABLES), so its regeneration check (`write --check`) is their one
check and align neither compares nor removes them; declared another writer's, `write` refuses before it reads a
copy."""

from __future__ import annotations

from pathlib import Path

import pytest
from utsusemi.bgi import profile_schema

import steamprofile as sp


def test_write_covers_exactly_the_tables_declared_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert profile_schema.owned(profile_schema.STEAMPROFILE, (sp.STEAM_FRAMING, sp.STEAM_HINTS)) == []
    tables = dict(profile_schema.TABLES)
    tables[sp.STEAM_HINTS] = profile_schema.Table(profile_schema.validate_hints, profile_schema.ALIGN)
    monkeypatch.setattr(profile_schema, "TABLES", tables)
    argv = ["write", "--check", "--json"]
    for opt in ("--hd", "--steam", "--jp", "--en", "--jp-inventory", "--en-inventory"):
        argv += [opt, str(tmp_path / "none")]  # never read: the refusal comes first
    assert sp.main(argv) == 1
    assert "hints-steam.json: its declared writer is align, not steamprofile" in capsys.readouterr().out
