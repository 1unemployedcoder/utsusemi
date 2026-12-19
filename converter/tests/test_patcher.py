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
from utsusemi.common import ToolMissingError, ToolVersionError, runner


@pytest.fixture(autouse=True)
def _encoders_there(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Mac whose Homebrew holds every encoder (a runner's may not): the tests of its absence say otherwise."""
    monkeypatch.setattr(runner, "homebrew_missing", lambda: [])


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
    # isolated: nothing of the folder it is started from, the user's site or the environment enters the conversion; no
    # bytecode written (a signed or read-only bundle); UTF-8 whatever the system's locale (a copy's Japanese folder)
    assert argv[:8] == [sys.executable, "-I", "-B", "-X", "utf8", "-m", "utsusemi.cli", "make-psp"]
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


def test_a_long_report_does_not_stop_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed step's report can be longer than a pipe holds (64 KiB on macOS, 4 KiB on Windows), and the child writes
    it while its stderr is still open: both are read at once."""
    stand_in = tmp_path / "stand_in.py"
    stand_in.write_text(
        "import json, sys\n"
        "print(json.dumps({'ok': False, 'result': {'failed_step': 'convert', 'problems': ['FAIL x' * 50000]}}))\n"
        "print('the last line', file=sys.stderr)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(Patcher, "command", lambda self: [sys.executable, "-I", str(stand_in)])
    got: list[str] = []
    result: list[tuple[str, int]] = []
    t = patcher.run_in_child(_ready(tmp_path), got.append, lambda out, code: result.append((out, code)))
    t.join(30)
    assert got == ["the last line"] and result and result[0][1] == 1
    assert Patcher.outcome(*result[0])[1].startswith("Refused at the step convert: FAIL x")


def test_on_a_mac_the_missing_encoders_are_named_before_a_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = _ready(tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(runner, "homebrew_missing", lambda: ["lame", "x264"])
    assert p.problems() == [
        "Homebrew has no lame, x264: open Terminal, run `brew install lame x264`, then press Make again."
    ]

    def no_brew() -> list[str]:
        raise ToolMissingError("brew: not found on PATH")

    monkeypatch.setattr(runner, "homebrew_missing", no_brew)
    (said,) = p.problems()
    assert said.startswith("Homebrew is missing") and "https://brew.sh" in said
    assert "`brew install ffmpeg lame x264`" in said

    def broken() -> list[str]:
        raise ToolVersionError("brew: printed no prefix")

    monkeypatch.setattr(runner, "homebrew_missing", broken)  # said, and the window still opens
    assert p.problems() == ["brew: printed no prefix"]
    monkeypatch.setattr(sys, "platform", "win32")  # Windows fetches its encoders: nothing to install
    assert p.problems() == []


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


@pytest.mark.skipif(
    os.environ.get("UTSUSEMI_TK_SMOKE") != "1", reason="the window is built where a display is meant for it (CI)"
)
def test_the_smoke_run_shows_the_window_once_and_reports(tmp_path: Path) -> None:
    """`--smoke FILE`, what tools/bundle.py check starts a bundle's own launcher with."""
    assert patcher.main(["--eboot", str(tmp_path / "none.pbp"), "--smoke", str(tmp_path / "report.json")]) == 0
    doc = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert doc["window"] == "Utsusemi patcher" and doc["eboot"] is False and doc["python"] == sys.executable
