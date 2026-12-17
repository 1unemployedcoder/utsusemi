# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The patcher's logic without a display (utsusemi.cli.patcher.Patcher; lane PUBLISH): the KoHD box only with the HD
version, what stops a run before it starts in the player's words, make-psp's command line for each choice, its
--progress lines as the bar's share, its --json document as the words the window shows (a refusal names its check);
and a run in a child process against a stand-in make-psp."""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

import pytest

from utsusemi.cli import patcher
from utsusemi.cli.patcher import Patcher


def _ready(tmp_path: Path, **over: object) -> Patcher:
    for d in ("jp", "en", "kohd"):
        (tmp_path / d).mkdir(exist_ok=True)
    (tmp_path / "EBOOT.PBP").write_bytes(b"\x00PBP")
    p = Patcher(tmp_path / "EBOOT.PBP", "hd+steam", str(tmp_path / "jp"), str(tmp_path / "en"), str(tmp_path / "kohd"))
    p.out = str(tmp_path / "out")
    for k, v in over.items():
        setattr(p, k, v)
    return p


def test_the_kohd_box_goes_only_with_hd(tmp_path: Path) -> None:
    p = _ready(tmp_path, use_kohd=True)
    assert p.kohd_allowed() and p.problems() == []
    assert p.command()[p.command().index("--kohd") + 1] == str(tmp_path / "kohd")
    p.version = "steam"
    assert not p.kohd_allowed() and "The KoHD patch goes only with the HD version." in p.problems()
    p.use_kohd = False
    assert p.problems() == [] and "--kohd" not in p.command() and "--jp" not in p.command()
    p.version = "hd+steam"
    assert p.problems() == [] and "--kohd" not in p.command()  # the KoHD chapter left out


def test_what_stops_a_run_is_said_before_it_starts(tmp_path: Path) -> None:
    p = _ready(tmp_path, jp=str(tmp_path / "none"), en="", out="", use_kohd=True)
    assert p.problems() == [
        "Choose the folder of the Japanese HD copy.",
        "Choose the folder of the English Steam copy.",
        "Choose a new, empty folder for the result.",
    ]
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "x").write_text("x", encoding="utf-8")
    p = _ready(tmp_path, out=str(tmp_path / "used"), eboot=tmp_path / "none.pbp", use_kohd=True)
    assert p.problems()[0] == "The result folder is not empty: choose a new one."
    assert p.problems()[1].startswith("The PSP program (EBOOT.PBP) is missing")


def test_the_command_is_make_psp_with_progress_and_json(tmp_path: Path) -> None:
    argv = _ready(tmp_path, use_kohd=True).command()
    assert argv[:4] == [sys.executable, "-m", "utsusemi.cli", "make-psp"]
    assert argv[argv.index("--version") + 1] == "hd+steam" and argv[-2:] == ["--progress", "--json"]
    assert argv[argv.index("--eboot") + 1] == str(tmp_path / "EBOOT.PBP")


def test_progress_lines_and_the_outcome_in_the_players_words() -> None:
    assert Patcher.progress('{"step": 3, "of": 7, "name": "dispatch", "state": "done"}') == (3 / 7, "dispatch: done")
    assert Patcher.progress('{"step": 1, "of": 7, "name": "inventory-jp", "state": "start"}') == (
        0.0,
        "inventory-jp: start",
    )
    assert Patcher.progress("convert: 12 assets") is None and Patcher.progress("[1, 2]") is None
    card = Path("/x/out/PSP/GAME/utsusemi")
    ok, words = Patcher.outcome(json.dumps({"ok": True, "result": {"card": str(card)}}), 0)
    assert ok and words == f"Done. Copy the folder PSP from {card.parents[2]} to the memory card's root."
    refused = {
        "ok": False,
        "result": {"failed_step": "align", "problems": ["make-psp: align: align: FAIL wrong copy: x"]},
    }
    ok, words = Patcher.outcome(json.dumps(refused), 1)
    assert not ok and words.startswith("Refused at the step align: ") and "wrong copy" in words
    ok, words = Patcher.outcome(json.dumps({"ok": False, "error": {"message": "the KoHD patch goes only..."}}), 2)
    assert not ok and words == "Refused: the KoHD patch goes only..."
    assert Patcher.outcome("", 9) == (False, "The conversion stopped (exit 9) without its report.")


def test_a_run_in_a_child_process_hands_its_lines_and_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stand_in = tmp_path / "stand_in.py"
    stand_in.write_text(
        "import json, sys\n"
        "print(json.dumps({'step': 1, 'of': 7, 'name': 'inventory-jp', 'state': 'done'}), file=sys.stderr)\n"
        "print(json.dumps({'ok': True, 'result': {'card': '/x/out/PSP/GAME/utsusemi'}}))\n",
        encoding="utf-8",
    )
    p = _ready(tmp_path)
    monkeypatch.setattr(Patcher, "command", lambda self: [sys.executable, "-I", str(stand_in)])
    got: list[str] = []
    ended = threading.Event()
    result: list[tuple[str, int]] = []

    def on_end(out: str, code: int) -> None:
        result.append((out, code))
        ended.set()

    patcher.run_in_child(p, got.append, on_end)
    assert ended.wait(30)
    assert [Patcher.progress(x) for x in got] == [(1 / 7, "inventory-jp: done")]
    assert Patcher.outcome(*result[0])[0]


@pytest.mark.skipif(
    os.environ.get("UTSUSEMI_TK_SMOKE") != "1", reason="the window is built where a display is meant for it (CI)"
)
def test_the_window_builds_and_its_kohd_box_follows_the_version(tmp_path: Path) -> None:
    """CI's runners (UTSUSEMI_TK_SMOKE=1, .github/workflows/ci.yml) build the window on macOS and Windows; the gate,
    on the developer's Mac, does not open windows."""
    p = _ready(tmp_path, version="steam")
    root, kohd_box = patcher.build(p)
    try:
        root.update_idletasks()
        assert kohd_box.instate(["disabled"])
    finally:
        root.destroy()
