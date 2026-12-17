# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The command line (docs/design/agents.md section 4, subsystems/converter.md section 7): every command
with --json prints exactly one JSON document, valid against spec/schemas/cli/<command>.json, and exits
0 ok, 1 a check failed, 2 usage, 3 missing input - each code tested per command on synthetic copies
(tests/synthetic.py) and a fake OpenBGI. The reference player's runs (trace, playthrough) need the real
player and a real copy: their command layer is tested on a summary of the shape the player returns."""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import struct
from pathlib import Path
from typing import Any, NoReturn

import pytest

import schema
import synthetic
from conftest import CI_RUNNER
from utsusemi import cli
from utsusemi.bgi import player
from utsusemi.bgi.arc import build_archive
from utsusemi.cli import front
from utsusemi.common import REPO_ROOT, name_hash, runner

Copies = dict[str, Path]
BAD_ARCHIVE = b"BURIKO ARC20" + struct.pack("<I", 99) + bytes(8)  # an index of 99 entries past the end


@pytest.fixture(scope="module")
def copies(tmp_path_factory: pytest.TempPathFactory) -> Copies:
    root = tmp_path_factory.mktemp("copies")
    return {
        "jp": synthetic.write_copy(root / "jp", "jp"),
        "en": synthetic.write_copy(root / "en", "en"),
        "openbgi": synthetic.fake_openbgi(root / "tools"),
        "root": root,
    }


def run_json(argv: list[str], capfd: pytest.CaptureFixture[str], code: int) -> dict[str, Any]:
    """Run with --json; the exit code must be `code` and stdout exactly one valid document."""
    got = cli.run([*argv, "--json"])
    out = capfd.readouterr().out
    if CI_RUNNER and got == 3 and "not found" in out and ("brew install" in out or "not on PATH" in out):
        pytest.skip(f"a pinned tool on this runner: {out.strip()[:200]}")  # CI only (conftest.CI_RUNNER)
    lines = out.splitlines()
    assert len(lines) == 1, out
    doc = json.loads(lines[0])
    command = argv[0] if argv and argv[0] in cli.commands() else None
    assert schema.validate(doc, command) == []
    assert (got, doc["exit"], doc["ok"], doc["command"]) == (code, code, code == 0, command)
    assert ("result" in doc) != ("error" in doc)
    assert ("error" in doc) == (code in (2, 3) or "result" not in doc)
    assert isinstance(doc, dict)
    return doc


def test_every_command_has_a_valid_schema_and_takes_json() -> None:
    files = sorted(p.stem for p in schema.SCHEMAS.glob("*.json") if p.stem != "common")
    assert files == sorted(cli.commands())
    for name in [*files, "common"]:
        assert schema.check_schema(schema.load(f"{name}.json"), f"{name}.json") == [], name
    sub = next(a for a in cli.build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    for name, parser in sub.choices.items():
        assert any("--json" in a.option_strings for a in parser._actions), name


def test_the_validator_rejects_what_the_schema_forbids() -> None:
    doc = {"command": "extract", "ok": True, "exit": 0, "result": {"entries_written": 1, "out": "/x"}}
    assert schema.validate(doc, "extract") == []
    assert schema.validate({**doc, "extra": 1}, "extract") == ["$: unexpected 'extra'"]
    assert schema.validate({**doc, "exit": 4}, "extract") != []
    assert schema.validate({**doc, "result": {"entries_written": -1, "out": "/x"}}, "extract") != []
    assert schema.check_schema({"type": "object", "oneOf": []}, "x.json") != []
    assert schema.check_schema({"type": "object", "anyOf": [{}]}, "x.json") != []


def test_a_document_holds_a_result_or_an_error_and_ok_follows_the_exit() -> None:
    """The critic's m9 of wave 1: every command's schema (common.json#/$defs/outcome) requires a result or an
    error, never both or neither, ok exactly when exit is 0, and the error kind of the exit code."""
    ok = {"command": "extract", "ok": True, "exit": 0, "result": {"entries_written": 1, "out": "/x"}}
    err = {"command": "extract", "ok": False, "exit": 3, "error": {"kind": "missing_input", "message": "m"}}
    assert schema.validate(ok, "extract") == [] and schema.validate(err, "extract") == []
    assert schema.validate({**err, "exit": 1, "error": {"kind": "crash", "message": "m"}}, "extract") == []
    seeds = [
        {**ok, "ok": False},  # ok against exit 0
        {**ok, "exit": 1, "ok": True},  # ok against exit 1
        ok | {"error": err["error"]},  # both
        {k: v for k, v in ok.items() if k != "result"},  # neither
        {**err, "exit": 2},  # missing_input under the usage code
        {**err, "error": {"kind": "crash", "message": "m"}},  # a crash under exit 3
        err | {"result": ok["result"]},
    ]
    for doc in seeds:
        assert schema.validate(doc, "extract") != [], doc
    for name in cli.commands():
        assert schema.load(f"{name}.json")["allOf"] == [{"$ref": "common.json#/$defs/outcome"}], name


def test_usage_without_a_command(capfd: pytest.CaptureFixture[str]) -> None:
    doc = run_json([], capfd, 2)
    assert doc["error"]["kind"] == "usage"
    assert run_json(["nonsense"], capfd, 2)["command"] is None


def test_help_with_json_is_a_usage_error(capfd: pytest.CaptureFixture[str]) -> None:
    """The critic's M5 of wave 1: --help prints prose, so with --json it is a usage error - one document, no
    prose - for every command, without one, and abbreviated."""
    assert "--help" in run_json(["--help"], capfd, 2)["error"]["message"]
    for name in cli.commands():
        assert run_json([name, "--help"], capfd, 2)["error"]["kind"] == "usage", name
    run_json(["list", "--hel"], capfd, 2)


def test_an_unreadable_input_and_a_crash_print_one_document(
    copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The critic's M5 of wave 1: an input that exists but cannot be read is a missing input (3), and an error
    the converter did not foresee is a crash (1, kind `crash`, its traceback on stderr) - one document each."""
    locked = tmp_path / "locked.arc"
    locked.write_bytes((copies["jp"] / "data02000.arc").read_bytes())
    locked.chmod(0)
    try:
        doc = run_json(["list", str(locked)], capfd, 3)
    finally:
        locked.chmod(0o644)
    assert doc["error"]["kind"] == "missing_input" and str(locked) in doc["error"]["message"]

    def boom(_a: argparse.Namespace) -> NoReturn:
        raise RuntimeError("an unforeseen failure")

    monkeypatch.setattr(front, "cmd_list", boom)
    got = cli.run(["list", str(copies["jp"] / "data02000.arc"), "--json"])
    out, err = capfd.readouterr()
    doc = json.loads(out)
    assert got == 1 and len(out.splitlines()) == 1 and schema.validate(doc, "list") == []
    assert doc["error"] == {"kind": "crash", "message": "RuntimeError: an unforeseen failure"}
    assert "Traceback" in err and "an unforeseen failure" in err

    def io_error(_a: argparse.Namespace) -> NoReturn:
        raise OSError(errno.EIO, "input/output error", str(locked))

    monkeypatch.setattr(front, "cmd_list", io_error)  # any other OSError: the run failed (1)
    doc = run_json(["list", str(locked)], capfd, 1)
    assert doc["error"]["kind"] == "failed" and str(locked) in doc["error"]["message"]


def test_list(copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    doc = run_json(["list", str(copies["jp"] / "data02000.arc")], capfd, 0)
    assert [e["name"] for e in doc["result"]["entries"]] == ["bg_room", "pick_0", "pick_1"]
    (tmp_path / "bad.arc").write_bytes(BAD_ARCHIVE)
    assert run_json(["list", str(tmp_path / "bad.arc")], capfd, 1)["error"]["kind"] == "failed"
    run_json(["list"], capfd, 2)
    assert run_json(["list", str(tmp_path / "none.arc")], capfd, 3)["error"]["kind"] == "missing_input"


def test_extract(copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    arc = str(copies["jp"] / "data02000.arc")
    assert run_json(["extract", arc, "--out", str(tmp_path / "x"), "--raw"], capfd, 0)["result"]["entries_written"] == 3
    (tmp_path / "bad.arc").write_bytes(BAD_ARCHIVE)
    run_json(["extract", str(tmp_path / "bad.arc"), "--out", str(tmp_path / "y")], capfd, 1)
    run_json(["extract", arc, "--out", str(REPO_ROOT / "build" / "never")], capfd, 2)
    run_json(["extract", str(tmp_path / "none.arc"), "--out", str(tmp_path / "z")], capfd, 3)


def _inventory(game: Path, out: Path, jp: Path | None = None) -> list[str]:
    fast = ["--no-deep-audio", "--no-movie-decode", "--workers", "1"]
    return ["inventory", "--game", str(game), "--out", str(out), *fast, *(["--jp", str(jp)] if jp else [])]


def test_inventory(copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    doc = run_json(_inventory(copies["jp"], tmp_path / "inv"), capfd, 0)
    assert doc["result"]["totals"]["entries"] == 7 and doc["result"]["failures"] == []
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "data01001.arc").write_bytes((copies["jp"] / "data02000.arc").read_bytes()[:-40])
    assert run_json(_inventory(broken, tmp_path / "inv2", copies["jp"]), capfd, 1)["result"]["totals"]["failures"] >= 1
    assert run_json(_inventory(broken, tmp_path / "inv4"), capfd, 1)["error"]["kind"] == "failed"  # a broken archive
    pictures_only = tmp_path / "pictures_only"
    pictures_only.mkdir()
    (pictures_only / "data02000.arc").write_bytes((copies["jp"] / "data02000.arc").read_bytes())
    doc = run_json(_inventory(pictures_only, tmp_path / "inv5"), capfd, 3)  # no scenario file: the key has no input
    assert doc["error"]["kind"] == "missing_input" and "no scenario file" in doc["error"]["message"]
    run_json(_inventory(copies["jp"], REPO_ROOT / "build" / "never"), capfd, 2)
    run_json(_inventory(tmp_path / "none", tmp_path / "inv3"), capfd, 3)


def _census(c: Copies, out: Path, *more: str) -> list[str]:
    return ["census", "--game", str(c["jp"]), "--out", str(out), "--openbgi", str(c["openbgi"]), *more]


def test_census(copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    doc = run_json(_census(copies, tmp_path / "c", "--no-decompile", "--no-programs"), capfd, 0)
    assert doc["result"]["totals"]["scenario_files"] == 2 and doc["result"]["programs"] is None
    # the fake decompiles nothing: every scenario file is a decompile failure
    doc = run_json(_census(copies, tmp_path / "c2", "--no-programs"), capfd, 1)
    assert doc["result"]["totals"]["decompile_failed"] == 2
    run_json(["census", "--game", str(copies["jp"])], capfd, 2)
    run_json(_census({**copies, "jp": tmp_path / "none"}, tmp_path / "c3"), capfd, 3)
    doc = run_json(_census({**copies, "openbgi": tmp_path / "no-openbgi"}, tmp_path / "c4"), capfd, 3)
    assert "openbgi: not found" in doc["error"]["message"]


def _fake_player(root: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    exe = root / "openbgi-player" / "bin" / "openbgi"
    exe.parent.mkdir(parents=True)
    exe.write_text(f'#!/bin/sh\necho "the player speaks"\nexit {code}\n', encoding="ascii")
    exe.chmod(0o755)
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    patches = "".join(f"patch={x}\n" for x in runner.pinned_patches())  # the pinned list the build script stamps
    (root / "openbgi-player" / "STAMP").write_text(
        f"commit={runner.pins()['openbgi-player']}\n{patches}sha256.openbgi={digest}\n", encoding="ascii"
    )
    monkeypatch.setattr(runner, "TOOLS_DIR", root)


def test_play(
    copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = str(tmp_path / "data")
    monkeypatch.setattr(runner, "TOOLS_DIR", tmp_path / "no-tools")
    run_json(["play", "--game", str(copies["jp"]), "--data", data], capfd, 3)  # no player built
    _fake_player(tmp_path / "ok", monkeypatch, 0)
    assert run_json(["play", "--game", str(copies["jp"]), "--data", data], capfd, 0)["result"] == {"player_exit": 0}
    _fake_player(tmp_path / "bad", monkeypatch, 5)
    assert run_json(["play", "--game", str(copies["jp"]), "--data", data], capfd, 1)["result"]["player_exit"] == 5
    run_json(["play"], capfd, 2)
    run_json(["play", "--game", str(copies["jp"]), "--data", str(REPO_ROOT / "build" / "never")], capfd, 2)
    run_json(["play", "--game", str(tmp_path / "none"), "--data", data], capfd, 3)


def _summary(finished: bool) -> dict[str, Any]:
    """A trace summary of the shape player.trace_scene returns (its keys this command reads)."""
    cov = {
        "commands_executed": 9,
        "distinct_offsets": 7,
        "sites_executed": 5,
        "static_command_sites": 6,
        "offsets_with_another_token": [],
        "argc_unlike_simulation": [],
    }
    return {
        "scene": "sc_a",
        "entry": "stub",
        "pace": "auto",
        "coverage": cov,
        "choices": [1],
        "stop": None if finished else {"reason": "budget"},
        "repeats": [{"equal": True}],
        "fold_check": None,
        "finished": finished,
    }


def test_trace(
    copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inv = tmp_path / "entries.csv"
    inv.write_text("archive,name,category,duration_s\n", encoding="utf-8")
    argv = [
        "trace",
        "--game",
        str(copies["jp"]),
        "--scene",
        "sc_a",
        "--out",
        str(tmp_path / "t"),
        "--inventory",
        str(inv),
    ]
    monkeypatch.setattr(runner, "TOOLS_DIR", tmp_path / "no-tools")
    run_json(argv, capfd, 3)  # no headless player built
    monkeypatch.setattr(player, "trace_scene", lambda *_a: _summary(True))
    doc = run_json(argv, capfd, 0)
    assert doc["result"]["finished"] and doc["result"]["stop"] is None
    monkeypatch.setattr(player, "trace_scene", lambda *_a: _summary(False))
    assert run_json(argv, capfd, 1)["result"]["stop"] == "budget"
    run_json(["trace", "--game", str(copies["jp"])], capfd, 2)
    run_json([*argv[:5], "--out", str(REPO_ROOT / "build" / "never")], capfd, 2)
    run_json([*argv, "--state-in", str(tmp_path / "none.txt")], capfd, 3)
    run_json([*argv[:7], "--inventory", str(tmp_path / "none.csv")], capfd, 3)  # the default budget needs it
    monkeypatch.setattr(player, "trace_scene", lambda *_a: _summary(True))
    assert run_json([*argv[:7], "--max-ms", "5", "--inventory", str(tmp_path / "none.csv")], capfd, 0)["ok"]


def _runs(problems: int) -> list[dict[str, Any]]:
    cov = {"sc_a": {"sites_executed": 3, "static_command_sites": 4, "problems": problems}}
    run = {"run": "r1", "commands_total": 12, "entered": ["sc_a"], "coverage": cov, "choices": [], "stop": None}
    return [run | {"finished": True, "global_flags_in": [], "global_flags_out": [1]}]


def test_playthrough(
    copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    argv = ["playthrough", "--game", str(copies["jp"]), "--out", str(tmp_path / "p"), "--run", "r1", "new"]
    monkeypatch.setattr(runner, "TOOLS_DIR", tmp_path / "no-tools")
    run_json(argv, capfd, 3)
    monkeypatch.setattr(player, "playthrough", lambda *_a, **_k: _runs(0))
    assert run_json(argv, capfd, 0)["result"]["runs"][0]["files_entered"] == 1
    monkeypatch.setattr(player, "playthrough", lambda *_a, **_k: _runs(2))
    assert run_json(argv, capfd, 1)["result"]["runs"][0]["problems"] == 2
    run_json(["playthrough", "--game", str(copies["jp"])], capfd, 2)
    run_json(["playthrough", "--game", str(tmp_path / "none"), "--run", "r1", "new"], capfd, 3)


def test_retrace(
    copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`retrace` (ruling W3-R38): the re-run's other-thread lines go to background.jsonl under the digest of the
    trace's commands, the motion record threads' returns within the window of the sprite commands that took time to
    returns.jsonl under the digest of the commands up to it; a second run writes the same bytes; a re-run whose
    commands differ writes nothing (exit 1); the trace's folder is printed by its kind and hash (ruling W3-R43 m3).
    The motion programs are synthetic (conftest.py): the profile holds the game's by the hashes of their names (ruling
    LR-77), and the patched player gets their names from the copy."""
    from utsusemi.bgi import assets, sides

    motion = tuple(synthetic.PROGRAMS[k] for k in ("path", "mask", "fade"))
    monkeypatch.setattr(assets, "program_names", lambda _game: {name_hash(n): n for n in motion})

    trace = tmp_path / "t"
    trace.mkdir()
    runs = [(0x10, "0x300", 3000, 3600), (0x20, "0x140", 5000, 5100)]
    cmds = [{"ev": "cmd", "seq": k, "file": "Main", "off": f"{off:#x}", "token": tok, "t0": a, "t1": b, "f0": 0,
             "f1": 0} for k, (off, tok, a, b) in enumerate(runs)]  # fmt: skip
    (trace / "trace.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cmds), encoding="utf-8")
    (trace / "summary.json").write_text(json.dumps({"scene": "main", "stop_rule": "leave"}), encoding="utf-8")
    (trace / "input.txt").write_text("0 click 1 1\n", encoding="utf-8")
    bg = '{"ev":"op","tid":3,"pc":"ctl._bp","n":"sys.thread_recv","t":3000}\n'
    move, anim = "pathprog._bp", "animprog._bp"
    lines = [f"  {t} T{k} {p}  000010 (000020): 08" for t, k, p in ((999, 7, move), (1500, 7, move), (1500, 9, anim))]
    lines.append(f"  2000 T7 {move}  000010 (000020): 08")

    late = [0]

    def host(_b: Path, _h: list[str], _e: list[str], env: dict[str, str], log: Path, _t: int) -> None:
        run = [c | {"t1": int(str(c["t1"])) + late[0]} for c in cmds]
        Path(env["BGI_TRACE_JSONL"]).write_text("".join(json.dumps(c) + "\n" for c in run) + bg, encoding="utf-8")
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        assert env["BGI_TRACE"] == ",".join(motion) and env["BGI_TRACE_FROM"] == "999"

    monkeypatch.setattr(player, "find_player", lambda *_a: tmp_path / "host")
    monkeypatch.setattr(player, "run_host", host)
    argv = ["retrace", "--game", str(copies["jp"]), "--trace", str(trace), "--work", str(tmp_path / "w")]
    doc = run_json(argv, capfd, 0)
    assert doc["result"]["background_lines"] == 1 and doc["result"]["trace"] == sides.label(trace)
    assert "/t" not in str(doc["result"]["trace"])  # the folder's name only hashed (ruling W3-R43 m3)
    assert doc["result"]["returns"] == {"window_ms": [3000, 3600], "commands": 1, "returns": 1}
    first = [(trace / n).read_bytes() for n in (sides.BACKGROUND, sides.RETURNS)]
    assert first[0].splitlines()[1:] == [bg.strip().encode()]
    assert sides.returns(trace / "trace.jsonl", sides.commands(trace / "trace.jsonl")) == []  # no own time: no record
    run_json(argv, capfd, 0)
    assert [(trace / n).read_bytes() for n in (sides.BACKGROUND, sides.RETURNS)] == first  # deterministic
    late[0] = 1
    (trace / sides.RETURNS).unlink()
    run_json(argv, capfd, 1)
    assert not (trace / sides.RETURNS).exists()
    run_json([*argv[:4], str(tmp_path / "none")], capfd, 3)
    run_json([*argv[:6], str(REPO_ROOT / "build" / "never")], capfd, 2)


@pytest.fixture(scope="module")
def census_dir(copies: Copies) -> Path:
    out = copies["root"] / "census"
    assert cli.run(_census(copies, out, "--no-decompile", "--no-programs")) == 0
    return out


def test_evidence(census_dir: Path, capfd: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    (tmp_path / "traces").mkdir()
    argv = ["evidence", "--census", str(census_dir / "census.json"), "--traces", str(tmp_path / "traces")]
    doc = run_json([*argv, "--out", str(tmp_path / "e"), "--root", str(tmp_path)], capfd, 0)
    assert doc["result"]["traces"] == 0 and doc["result"]["executed"] == 0
    run_json(["evidence", "--out", str(tmp_path / "e")], capfd, 2)
    run_json([*argv[:3], "--out", str(REPO_ROOT / "build" / "never")], capfd, 2)
    run_json(["evidence", "--census", str(tmp_path / "none.json"), "--out", str(tmp_path / "e")], capfd, 3)
    run_json([*argv, "--out", str(tmp_path / "e"), "--trace", str(tmp_path / "none.jsonl")], capfd, 3)


def test_coverage(
    copies: Copies, census_dir: Path, capfd: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UTSUSEMI_OPENBGI", str(copies["openbgi"]))  # the command has no --openbgi
    argv = ["coverage", "--game", str(copies["jp"]), "--census", str(census_dir / "census.json")]
    doc = run_json([*argv, "--out", str(tmp_path / "cov"), "--root", str(tmp_path)], capfd, 0)
    assert doc["result"]["totals"]["scenario_files"] == 2 and doc["result"]["errors"] == []
    census = json.loads((census_dir / "census.json").read_text(encoding="utf-8"))
    census["commands"][0]["count"] += 1  # a census that disagrees with the sites the simulation finds
    (tmp_path / "census.json").write_text(json.dumps(census), encoding="utf-8")
    argv1 = ["coverage", "--game", str(copies["jp"]), "--census", str(tmp_path / "census.json")]
    doc = run_json([*argv1, "--out", str(tmp_path / "cov1"), "--root", str(tmp_path)], capfd, 1)
    assert [e["token"] for e in doc["result"]["errors"]] == [census["commands"][0]["token"]]
    run_json(["coverage", "--game", str(copies["jp"])], capfd, 2)
    run_json([*argv, "--out", str(REPO_ROOT / "build" / "never")], capfd, 2)
    run_json([*argv, "--out", str(tmp_path / "cov"), "--notes", str(tmp_path / "none.json")], capfd, 3)


def test_commands(
    copies: Copies, census_dir: Path, capfd: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UTSUSEMI_OPENBGI", str(copies["openbgi"]))
    d = tmp_path / "census"
    d.mkdir()
    (d / "census.json").write_bytes((census_dir / "census.json").read_bytes())
    common = ["--census", str(d / "census.json"), "--out", str(d), "--root", str(tmp_path)]
    assert cli.run(["coverage", "--game", str(copies["jp"]), *common]) == 0
    (tmp_path / "traces").mkdir()
    assert cli.run(["evidence", "--traces", str(tmp_path / "traces"), *common]) == 0
    capfd.readouterr()
    doc = run_json(["commands", "--census-dir", str(d)], capfd, 0)  # the profile judges the synthetic tokens too
    assert doc["result"]["judged"] == doc["result"]["commands"] > 0
    assert run_json(["commands", "--census-dir", str(d), "--check"], capfd, 0)["result"]["problems"] == []
    (d / "commands.md").write_text("stale\n", encoding="utf-8")
    doc = run_json(["commands", "--census-dir", str(d), "--check"], capfd, 1)
    assert doc["result"]["check"] and any("commands.md" in p for p in doc["result"]["problems"])
    run_json(["commands", "--census-dir", str(d), "--check", "--render-only"], capfd, 2)
    run_json(["commands", "--census-dir", str(tmp_path / "none")], capfd, 3)


@pytest.fixture(scope="module")
def inventories(copies: Copies) -> list[str]:
    """`--jp-inventory`/`--en-inventory` of the synthetic copies (their decode digests, for align)."""
    return synthetic.inventories(copies["jp"], copies["en"], copies["root"] / "inventories")


def _align(c: Copies, inv: list[str], out: Path, profile: Path, *more: str) -> list[str]:
    argv = ["align", "--jp", str(c["jp"]), "--en", str(c["en"]), "--out", str(out), "--profile", str(profile)]
    return [*argv, *inv, "--openbgi", str(c["openbgi"]), *more]


def test_align(copies: Copies, inventories: list[str], capfd: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    doc = run_json(_align(copies, inventories, tmp_path / "a", profile), capfd, 0)
    assert doc["result"]["files_aligned"] == 1 and (profile / "ui.json").is_file()
    assert doc["result"]["decode_digests"]["jp"]["counts"] == {"cbg2": 0, "cbg1": 3, "bf_movie_frames": 0}
    doc = run_json(_align(copies, inventories, tmp_path / "a", profile, "--check"), capfd, 0)
    assert doc["result"]["problems"] == []
    doc = run_json(_align(copies, inventories, tmp_path / "a", tmp_path / "empty", "--check"), capfd, 1)
    assert doc["result"]["copy_check"] == "wrong_copy" and any("missing" in p for p in doc["result"]["problems"])


def test_align_check_tells_a_wrong_copy_from_a_drift(
    copies: Copies, inventories: list[str], capfd: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """profile.md section 3: the published check value tells another JP copy (every hash differs, nothing is
    compared) from a drift of the same copy (a table that is not current)."""
    profile = tmp_path / "profile"
    run_json(_align(copies, inventories, tmp_path / "a", profile), capfd, 0)
    table = profile / "alignment" / "en" / f"{name_hash('sc_a')}.json"  # the table of sc_a, by its name's hash
    table.write_text(table.read_text(encoding="ascii").replace('"1:1"', '"n:m"', 1), encoding="ascii")
    doc = run_json(_align(copies, inventories, tmp_path / "a", profile, "--check"), capfd, 1)
    assert doc["result"]["copy_check"] == "same_copy"
    assert doc["result"]["problems"] == [
        f"alignment/en/{name_hash('sc_a')}.json drifted: not what this copy aligns to (run `utsusemi align` without "
        "--check)"
    ]
    other = synthetic.write_copy(tmp_path / "jp2", "jp")  # another JP copy: one line of its scenario changed
    files = [
        (
            "sc_a",
            synthetic.scenario_file(
                [("first line A", "Speaker"), ("second line a", 0)], ["label one", "label two"], "vq_000001"
            ),
        ),
        ("sc_b", synthetic.scenario_file([("only line b", 0)], [], None)),
    ]
    (other / "data01001.arc").write_bytes(build_archive(files))
    other_inventories = synthetic.inventories(other, copies["en"], tmp_path / "inventories")
    doc = run_json(_align({**copies, "jp": other}, other_inventories, tmp_path / "a", profile, "--check"), capfd, 1)
    assert (
        doc["result"]["copy_check"] == "wrong_copy"
        and doc["result"]["profile_key_check"]
        != json.loads((profile / "alignment" / "summary.json").read_text())["profile_key_check"]
    )
    assert [p for p in doc["result"]["problems"] if "drifted" in p] == []
    run_json(["align", "--jp", str(copies["jp"])], capfd, 2)
    run_json(_align(copies, inventories, REPO_ROOT / "build" / "never", profile), capfd, 2)
    run_json(_align({**copies, "en": tmp_path / "none"}, inventories, tmp_path / "a", profile), capfd, 3)
    run_json(
        _align(copies, ["--jp-inventory", str(tmp_path / "none.json"), *inventories[2:]], tmp_path / "a", profile),
        capfd,
        3,
    )


def test_align_checks_and_removes_only_its_own_tables(
    copies: Copies, inventories: list[str], capfd: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Ruling LR-366: every profile file has one declared writer (profile_schema.TABLES); align compares and removes
    only its own, so the tables of steamprofile, the menu-review and frame-review pages, gamenames and shipmeasured
    neither drift align --check nor vanish on a write; a file no writer declares fails both, and nothing is written
    then."""
    from utsusemi.bgi import decisions, hints
    from utsusemi.ir import menupos

    profile = tmp_path / "profile"
    run_json(_align(copies, inventories, tmp_path / "a", profile), capfd, 0)
    others = {
        "hints-steam.json": hints.document([]),
        "framing-steam.json": decisions.document({}),
        "menu_offsets.json": menupos.document({}),
        "framing.json": decisions.document({}),
        "names.json": {"format": "utsusemi-names/1", "longest": 0, "wide_longest": 0, "names": []},
        "measured.json": {"format": "utsusemi-measured/5"},
    }
    for rel, doc in others.items():
        (profile / rel).write_text(json.dumps(doc), encoding="ascii")
    doc = run_json(_align(copies, inventories, tmp_path / "a", profile, "--check"), capfd, 0)
    assert doc["result"]["problems"] == []
    run_json(_align(copies, inventories, tmp_path / "a", profile), capfd, 0)
    assert all((profile / rel).is_file() for rel in others)
    (profile / "stray.json").write_text("{}", encoding="ascii")
    stray = ["stray.json: no declared writer (no command writes it; utsusemi.bgi.profile_schema.TABLES)"]
    assert (
        run_json(_align(copies, inventories, tmp_path / "a", profile, "--check"), capfd, 1)["result"]["problems"]
        == stray
    )
    ui = (profile / "ui.json").read_bytes()
    (profile / "ui.json").write_bytes(ui + b" ")
    assert run_json(_align(copies, inventories, tmp_path / "a", profile), capfd, 1)["result"]["problems"] == stray
    assert (profile / "stray.json").is_file() and (profile / "ui.json").read_bytes() == ui + b" "


def test_channels(copies: Copies, capfd: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """The channel measurements of the copy's sounds (pass 7's input): written, reused from the file for the archives
    whose SHA-256 is unchanged, the usage and the missing inputs."""
    assert cli.run(_inventory(copies["jp"], tmp_path / "inv")) == 0
    argv = ["channels", "--inventory", str(tmp_path / "inv" / "inventory.json"), "--game", str(copies["jp"])]
    capfd.readouterr()
    doc = run_json([*argv, "--out", str(tmp_path / "c")], capfd, 0)
    written = (tmp_path / "c" / "channels.json").read_bytes()
    assert doc["result"]["sounds"] >= 1 and doc["result"]["equal"] <= doc["result"]["sounds"]
    assert run_json([*argv, "--out", str(tmp_path / "c")], capfd, 0)["result"] == doc["result"]
    assert (tmp_path / "c" / "channels.json").read_bytes() == written
    run_json(["channels", "--game", str(copies["jp"])], capfd, 2)
    run_json([*argv, "--out", str(REPO_ROOT / "build" / "never")], capfd, 2)
    run_json([*argv[:2], str(tmp_path / "none.json"), *argv[3:], "--out", str(tmp_path / "c")], capfd, 3)


def test_convert(capfd: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    doc = run_json(["convert", "--synthetic", "--out", str(tmp_path / "package")], capfd, 0)
    result = doc["result"]
    assert (
        result["packs"] == len(sorted((tmp_path / "package").glob("*.usp")))
        and result["classes"]["script"]["assets"] == 3
    )
    assert json.loads((tmp_path / "package" / "manifest.json").read_text())["package_id"] == result["package_id"]
    usage = "--synthetic, or the HD mode's inputs"
    assert usage in run_json(["convert", "--out", str(tmp_path / "copy")], capfd, 2)["error"]["message"]
    half = ["convert", "--game", str(tmp_path), "--out", str(tmp_path / "copy")]  # some copies' inputs, not all
    assert usage in run_json(half, capfd, 2)["error"]["message"]
    mixed = ["convert", "--synthetic", "--game", str(tmp_path), "--out", str(tmp_path / "copy")]
    assert usage in run_json(mixed, capfd, 2)["error"]["message"]
    assert run_json(
        ["convert", "--synthetic", "--out", str(tmp_path / "p"), "--fonts", str(tmp_path / "none")], capfd, 3
    )


def test_prose_without_json(copies: Copies, capfd: pytest.CaptureFixture[str]) -> None:
    assert cli.run(["list", str(copies["jp"] / "data02000.arc")]) == 0
    out = capfd.readouterr().out
    assert out.startswith("# data02000.arc: ARC20, 3 entries") and not out.lstrip().startswith("{")
