# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The gate's pytest runs side by side (tools/check.sh `sharded`): runs given the same `--shard DIR` share the test
files pytest collected. Each run takes the next file no run has taken yet (a claim file in DIR, created exclusively),
runs it whole, then takes the next, so the runs together run every collected test exactly once, each file whole in one
run (its module fixtures built once), and a run busy with a long file takes fewer of the others. Without `--shard` it
changes nothing; give it as one word, `--shard=DIR` (pytest takes a separate DIR for a test path before it knows
the option). A plain pytest hook pair, re-exported by converter/tests/conftest.py and tools/tests/conftest.py.
(pytest-xdist would add a dependency to converter/uv.lock, whose digest keys every cached asset of the converter and
every data-check input stamp: one test tool would re-encode every package's assets and stale every input.)"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from pathlib import Path

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--shard", default=None, metavar="DIR", help="share the test files with the runs given it")


def claim(folder: Path, test_file: Path) -> bool:
    """Whether this run takes `test_file`: the first to create its claim in `folder` does."""
    name = hashlib.sha256(str(test_file).encode()).hexdigest()
    try:
        os.close(os.open(folder / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        return False
    return True


@pytest.hookimpl(tryfirst=True)
def pytest_runtestloop(session: pytest.Session) -> bool | None:
    """pytest's own loop (_pytest.main.pytest_runtestloop) over the files this run claims, one at a time."""
    folder = session.config.getoption("--shard")
    if folder is None:
        return None
    if session.testsfailed and not session.config.option.continue_on_collection_errors:
        raise session.Interrupted(f"{session.testsfailed} error(s) during collection")
    if session.config.option.collectonly:
        return True
    files: dict[Path, list[pytest.Item]] = {}
    for item in session.items:
        files.setdefault(item.path, []).append(item)
    mine: Iterator[list[pytest.Item]] = (group for path, group in files.items() if claim(Path(folder), path))
    group = next(mine, None)
    while group is not None:
        following = None
        for k, item in enumerate(group):
            if k + 1 < len(group):
                nextitem: pytest.Item | None = group[k + 1]
            else:  # the next file is claimed as this one's last test starts: its fixtures' teardown knows what follows
                following = next(mine, None)
                nextitem = following[0] if following else None
            item.config.hook.pytest_runtest_protocol(item=item, nextitem=nextitem)
            if session.shouldfail:
                raise session.Failed(session.shouldfail)
            if session.shouldstop:
                raise session.Interrupted(session.shouldstop)
        group = following
    return True
