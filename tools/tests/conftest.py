# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The repository tools import each other from tools/; the tests import them the same way. No test reads the Mac's
own mounts: the card a PSP in USB mode mounts is looked for in a folder of the test's own (`psp.VOLUMES`), so a card
mounted on the Mac while the tests run changes nothing."""

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psp

# the gate's --shard (tools/shard.py)
from shard import pytest_addoption as pytest_addoption
from shard import pytest_runtestloop as pytest_runtestloop


@pytest.fixture(autouse=True)
def no_mounted_card(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The volumes a test sees: an empty folder of its own (a test that wants a card puts one there)."""
    volumes = tmp_path_factory.mktemp("Volumes")
    monkeypatch.setattr(psp, "VOLUMES", volumes)
    yield volumes
