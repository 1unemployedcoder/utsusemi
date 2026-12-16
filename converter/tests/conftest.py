# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
import os
import sys
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import Any

import pytest

from utsusemi.common import name_hash

# the test helpers (encoders.py, synthetic.py, schema.py) sit beside the tests
sys.path.insert(0, str(Path(__file__).parent))
sys.path.append(str(Path(__file__).resolve().parents[2] / "tools"))  # the gate's --shard (tools/shard.py)

from shard import pytest_addoption as pytest_addoption
from shard import pytest_runtestloop as pytest_runtestloop

# X-UB-1 (docs/design/style.md): the gate's `converter-ub` step runs these tests a second time on the C
# extensions built with the undefined-behaviour sanitizer; UTSUSEMI_UB_DIR is the folder of that build's
# bgi/_native and its sibling psp/ the folder of psp/_native, each searched before the package's own (the Python
# sources stay the repository's)
UB_DIR = os.environ.get("UTSUSEMI_UB_DIR")
if UB_DIR:
    import utsusemi.bgi
    import utsusemi.psp

    folders = {utsusemi.bgi: Path(UB_DIR), utsusemi.psp: Path(UB_DIR).parent / "psp"}
    for package, folder in folders.items():
        package.__path__.insert(0, str(folder))
    from utsusemi.bgi import _native as bgi_native
    from utsusemi.psp import _native as psp_native

    for native, folder in zip((bgi_native, psp_native), folders.values(), strict=True):
        if Path(str(native.__file__)).parent != folder:
            raise RuntimeError(f"X-UB-1: {native.__name__} loaded from {native.__file__}, not from {folder}")


@pytest.fixture(autouse=True, scope="session")
def _synthetic_profile_names() -> Iterator[None]:
    """The game profile names the archives the code opens by the hashes of the game's names (ruling LR-77); the
    synthetic copies and traces name theirs and the system programs otherwise (synthetic.ARCHIVES, PROGRAMS): the
    profile's hashes point at the synthetic names for the whole session (module fixtures build copies too)."""
    from synthetic import ARCHIVES, PROGRAMS
    from utsusemi.bgi import evidence, sides, tickgrid
    from utsusemi.bgi.profiles.subahibi import archives

    h = {k: name_hash(v) for k, v in PROGRAMS.items()}
    with pytest.MonkeyPatch.context() as mp:
        for k, v in ARCHIVES.items():
            mp.setattr(archives, k, name_hash(v))
        mp.setattr(sides, "CONTROLLER", h["controller"])
        mp.setattr(sides, "FADE_THREAD", h["fade"])
        mp.setattr(sides, "MOVIE_MANAGER", h["movie"])
        mp.setattr(sides, "PASS_CALL", (h["pass"], sides.PASS_CALL[1]))
        mp.setattr(sides, "MOTION_PROGRAMS", (h["path"], h["mask"], h["fade"]))
        mp.setattr(tickgrid, "MANAGER", h["motion_manager"])
        mp.setattr(evidence, "DRIVER", h["driver"])
        yield


# CI only (.github/workflows/ci.yml sets UTSUSEMI_CI_RUNNER=1): a hosted runner has neither the Homebrew encoders at
# their pins (tools/versions.toml) nor PSPDEV, so a test that stops because a pinned tool is absent or off its pin is
# reported there as skipped, with the tool's message. The gate (make check, the variable unset) fails it as always.
CI_RUNNER = os.environ.get("UTSUSEMI_CI_RUNNER") == "1"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Generator[None, Any, None]:
    outcome = yield
    if not CI_RUNNER or call.excinfo is None:
        return
    from utsusemi.common.runner import ToolMissingError, ToolVersionError

    if call.excinfo.errisinstance((ToolMissingError, ToolVersionError)):
        rep = outcome.get_result()
        rep.outcome = "skipped"
        rep.longrepr = (str(item.path), item.location[1] or 0, f"a pinned tool on this runner: {call.excinfo.value}")
