# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""tools/package.py (the fast package, lane LOOP) on synthetic folders: the inputs' stamp moves for a step exactly when
what makes that step's output moves (the code its command reaches, its command line's files, the shared files), and a
stale or missing stamp refuses the inputs; `run` chains its stages (the conversion beside the timeline's middle and the
EBOOTs, then the host run beside the smoke in a folder of its own, then the smoke's trace against the host run's, then
the card tree) and stops where the package is not written; `oracle`, data-check's command-table step, takes a fresh
DATA_OUT's oracle tables only from an ORACLE_FROM of the same census and refuses the rest, and the full check's
reference traces DATA_OUT's own or ORACLE_FROM's (tools/reftraces.py), refusing a run without them. No game data: the
stages are stand-ins, the censuses and traces synthetic."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest
from utsusemi.cli import xmbart

import package as pk
import reftraces as rt


def _tree(tmp: Path) -> Path:
    """A copy of the repository's parts the stamp reads."""
    root = tmp / "repo"
    for rel in sorted({pk.PACKAGE, *pk.SHARED}):
        src = pk.ROOT / rel
        if src.is_dir():
            shutil.copytree(src, root / rel, ignore=shutil.ignore_patterns("__pycache__", "*.so"), dirs_exist_ok=True)
        else:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, root / rel)
    return root


def _touch(root: Path, module: str, name: str) -> None:
    """A statement added at the end of the top-level function `name` of `module` (a change to its code)."""
    path = root / pk.PACKAGE / Path(*module.split(".")[1:]).with_suffix(".py")
    if not path.is_file():
        path = path.with_suffix("") / "__init__.py"
    text = path.read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == name)
    lines = text.splitlines(keepends=True)
    indent = " " * fn.body[0].col_offset
    assert fn.end_lineno is not None
    lines.insert(fn.end_lineno, f"{indent}_seeded = 1\n")
    path.write_text("".join(lines), encoding="utf-8")


def _only(root: Path, step: str, others: list[str]) -> tuple[str, str]:
    """A function root of `step` that no step of `others` reaches."""
    pkg = root / pk.PACKAGE
    theirs = {r for o in others for r in pk.roots(pkg, *pk.INPUTS[o])}
    for module, name in pk.roots(pkg, *pk.INPUTS[step]):
        path = pkg / Path(*module.split(".")[1:]).with_suffix(".py")
        if (module, name) in theirs or not path.is_file():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(isinstance(n, ast.FunctionDef) and n.name == name for n in tree.body):
            return module, name
    raise AssertionError(f"no function only {step} reaches")


def test_each_input_step_is_stamped_by_what_makes_its_output(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    before = pk.digests(root)
    assert sorted(before) == sorted(pk.INPUTS) and len(set(before.values())) == len(before)  # one digest a step
    assert pk.digests(root) == before
    module, name = _only(root, "inventory", ["census", "align", "channels"])  # the seed: code only inventory reaches
    _touch(root, module, name)
    after = pk.digests(root)
    assert [s for s in pk.INPUTS if after[s] != before[s]] == ["inventory"]
    _touch(root, "utsusemi.ir.cost", next(iter(_functions(root, "utsusemi.ir.cost"))))  # the middle's: no input's
    assert pk.digests(root) == after
    (root / "tools" / "versions.toml").write_text("# a pin moved\n", encoding="utf-8")  # shared: every step's
    assert all(v != after[s] for s, v in pk.digests(root).items())


def _functions(root: Path, module: str) -> list[str]:
    path = root / pk.PACKAGE / Path(*module.split(".")[1:]).with_suffix(".py")
    return [n.name for n in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef)]


def test_the_command_lines_own_file_stamps_its_steps(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    before = pk.digests(root)
    path = root / pk.PACKAGE / "cli" / "data.py"  # align's and channels' command module
    path.write_text(path.read_text(encoding="utf-8") + "\n_SEEDED = 1\n", encoding="utf-8")
    after = pk.digests(root)
    assert sorted(s for s in pk.INPUTS if after[s] != before[s]) == ["align", "channels"]


def test_the_menus_offsets_leave_the_stamp_and_another_profile_table_moves_it(tmp_path: Path) -> None:
    """Ruling LR-356: the owner's places of the menus' buttons, which only `convert` reads, saved on the menu-review
    page leave every input step's stamp as it was; any other table of the profile still moves them all."""
    root = _tree(tmp_path)
    before = pk.digests(root)
    profile = root / "converter" / "src" / "utsusemi" / "bgi" / "profiles" / "subahibi"
    (profile / "menu_offsets.json").write_text('{"format": "utsusemi-menu-offsets/1", "sources": {}}\n', "ascii")
    assert pk.digests(root) == before, "the menus' offsets moved an input step's stamp"
    (profile / "framing.json").write_text("{}\n", encoding="ascii")
    assert all(v != before[s] for s, v in pk.digests(root).items()), "a profile table left a step's stamp"


def test_a_stale_or_missing_stamp_refuses_the_inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = tmp_path / "data"
    data.mkdir()
    with pytest.raises(pk.StaleError, match=r"no inputs\.json"):
        pk.stale(data)
    pk.write_stamp(data)
    assert pk.stale(data) == []
    doc = json.loads((data / pk.STAMP).read_text())
    doc["steps"]["census"] = "0" * 64  # the seed: the census of another tree
    (data / pk.STAMP).write_text(json.dumps(doc))
    assert pk.stale(data) == ["census"]
    with pytest.raises(pk.StaleError, match=r"stale inputs .*census"):
        pk.run(pk.Copies(tmp_path, tmp_path, data, tmp_path / "out"))
    assert pk.main(["inputs", "--data", str(data), "--check", "--json"]) == 1


# ---- run ------------------------------------------------------------------------------------------------------------


class _FakeJob:
    """A stage that does at once what its command would write."""

    runs: ClassVar[list[tuple[str, list[str]]]] = []
    fail: ClassVar[set[str]] = set()

    def __init__(self, name: str, cmd: list[str], log: Path, stdout: Path | None = None) -> None:
        self.name, self.log = name, log
        _FakeJob.runs.append((name, cmd))
        log.write_text("")
        out = Path(cmd[cmd.index("--out") + 1]) if "--out" in cmd else None
        if name == "convert" and name not in _FakeJob.fail and out is not None:
            out.mkdir(parents=True, exist_ok=True)
            (out / "manifest.json").write_text("{}")
            (out / "voice00.usp").write_bytes(b"pack")
        if name == "convert" and stdout is not None:
            found = 36 if "findings" in _FakeJob.fail else 0  # the ruled STOPs: the package written all the same
            ok = name not in _FakeJob.fail and not found
            stdout.write_text(json.dumps({"ok": ok, "result": {"middle_failures": found}}))
            Path(cmd[cmd.index("--middle") + 1]).write_text("the conversion's middle")  # `convert --middle`
        if name.startswith("eboot-"):
            eboot = Path(next(a for a in cmd if a.startswith("OUT=")).removeprefix("OUT=")) / "EBOOT.PBP"
            eboot.parent.mkdir(parents=True, exist_ok=True)
            eboot.write_bytes(b"eboot")
        trace = "OP 0 1 MSG 0 100\nOP 0 2 WAIT 100 200\n"
        if name == "hostrun" and out is not None:
            (out / "hostrun.txt").write_text(trace)
        if name == "smoke" and out is not None:
            game = out / "ppsspp" / "home" / ".ppsspp" / "PSP" / "GAME" / "utsusemi_slice"
            game.mkdir(parents=True)
            (game / "trace.txt").write_text(trace if "smoke-differs" not in _FakeJob.fail else trace[:20] + "9 9\n")
            assert not (out / "hostrun.txt").exists() and (out / "steps.jsonl").is_file()

    def wait(self) -> pk.Stage:
        failed = self.name in _FakeJob.fail or (self.name == "convert" and "findings" in _FakeJob.fail)
        return pk.Stage(self.name, not failed, 0.1, str(self.log))


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> pk.Copies:
    import slicekit.expect as ex
    import slicekit.package as spk

    _FakeJob.runs, _FakeJob.fail = [], set()
    monkeypatch.setattr(pk, "Job", _FakeJob)
    monkeypatch.setattr(pk, "stale", lambda data: [])
    monkeypatch.setattr(ex, "kept", lambda path: path.read_text())

    def never(*args: Any) -> None:
        raise AssertionError("the fast package ran the middle a second time")

    monkeypatch.setattr(ex, "middle", never)

    def write(out: Path, c: Any, d: Any, middled: Any) -> dict[str, Any]:
        assert middled == "the conversion's middle"  # the steps come from the package's own middle
        (out / "steps.jsonl").write_text("{}\n")
        return {}

    monkeypatch.setattr(ex, "write_expect", write)
    monkeypatch.setattr(spk, "directory", lambda p: p)
    monkeypatch.setattr(xmbart, "program", lambda eboot, game, facts: f"{eboot} of {game} {facts.name}".encode())
    import slicekit.hostrun as shr

    monkeypatch.setattr(shr, "parse", lambda lines: type("R", (), {"ops": [tuple(x.split()[1:]) for x in lines]}))
    inputs = tmp_path / "inputs"
    for rel in pk.FOLDERS:
        (inputs / rel).mkdir(parents=True)
    (inputs / "jp" / "trace-skip").mkdir()
    (inputs / pk.STAMP).write_text("{}")
    return pk.Copies(tmp_path / "jp", tmp_path / "en", inputs, tmp_path / "out", tmp_path / "cache")


def test_the_conversion_checks_the_skip_pacing_only_against_skip_traces_the_inputs_hold(tmp_path: Path) -> None:
    """Ruling LR-378: inputs made with ORACLE_FROM hold no reference traces, so their conversion runs without --traces
    (convert refuses a traces folder without a skip trace); inputs holding a skip trace check the profile's pacing."""
    data = tmp_path / "data"
    copies = pk.Copies(tmp_path / "jp", tmp_path / "en", data, tmp_path / "out")
    (data / "jp" / "census").mkdir(parents=True)
    assert "--traces" not in pk.convert_args(copies, data, tmp_path / "pkg", tmp_path / "middle")
    run = data / "jp" / "scene" / "skip"
    run.mkdir(parents=True)
    (run / "summary.json").write_text(json.dumps({"pace": "skip"}), encoding="utf-8")
    (run / "trace.jsonl").write_text("", encoding="utf-8")
    args = pk.convert_args(copies, data, tmp_path / "pkg", tmp_path / "middle")
    assert args[args.index("--traces") + 1] == str(data / "jp")


def test_run_chains_its_stages_and_leaves_the_card_tree(fake: pk.Copies) -> None:
    doc = pk.run(fake)
    names = [st["name"] for st in doc["stages"]]
    assert doc["ok"] and not doc["running"] and names[:2] == ["inputs", "convert"]
    assert names[-4:] == ["tree", "hostrun", "smoke", "smoke-vs-host"]
    assert {"expect-steps", "eboot-slice", "eboot-perf"} <= set(names) and "expect-middle" not in names
    convert = next(cmd for n, cmd in _FakeJob.runs if n == "convert")
    assert convert[convert.index("--cache") + 1] == str(fake.cache)
    middle = Path(convert[convert.index("--middle") + 1])
    assert middle.parent == fake.out / "slice" and not middle.exists()  # read once, then removed
    assert (fake.out / "data" / "jp" / "trace-skip").is_dir() and (fake.out / "data" / pk.STAMP).is_file()
    tree = fake.out / "tree" / "PSP" / "GAME" / pk.TITLE
    assert sorted(p.name for p in tree.iterdir()) == ["EBOOT.PBP", "voice00.usp"]
    perf = fake.out / "eboots" / "perf" / "EBOOT.PBP"
    assert (tree / "EBOOT.PBP").read_bytes() == f"{perf} of {fake.game} jp".encode()  # as make-psp dresses it
    assert json.loads((fake.out / "package.json").read_text())["ok"]


def test_a_package_of_the_same_converter_and_inputs_is_reused(fake: pk.Copies) -> None:
    """An iteration that changed only the runtime: the conversion and the timeline are what they were (T-REPRO), so
    only the EBOOTs, the host run and the smoke run again; a change to what the package is made of converts again."""
    assert pk.run(fake)["ok"]
    _FakeJob.runs = []
    doc = pk.run(fake)
    convert = next(st for st in doc["stages"] if st["name"] == "convert")
    assert doc["ok"] and convert["log"].startswith("reused") and "convert" not in [n for n, _ in _FakeJob.runs]
    assert {"eboot-slice", "eboot-perf", "hostrun", "smoke"} <= {n for n, _ in _FakeJob.runs}
    (fake.inputs / "align" / "pairs.jsonl").write_text("{}\n")  # the seed: the inputs moved
    _FakeJob.runs = []
    doc = pk.run(fake)
    assert doc["ok"] and "convert" in [n for n, _ in _FakeJob.runs]


def test_the_conversion_takes_the_measured_times_data_check_takes(
    fake: pk.Copies, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pass 10's measured GE times by site (tools/sitetimes.py; ruling LR-198), which data-check.sh's conversions take
    (its MEASURED, else its default where that file exists): the fast package's conversion takes the same file, and
    other measured times are another package (converted again); none, no `--measured`."""
    measured = tmp_path / "measured.json"
    measured.write_text('{"format": "utsusemi-measured/4", "runs": []}')
    timed = pk.Copies(fake.game, fake.en_game, fake.inputs, fake.out, fake.cache, measured)
    assert pk.run(timed)["ok"]
    convert = next(cmd for n, cmd in _FakeJob.runs if n == "convert")
    assert convert[convert.index("--measured") + 1] == str(measured)
    _FakeJob.runs = []
    measured.write_text('{"format": "utsusemi-measured/4", "runs": [{}]}')  # the seed: other runs measured
    assert pk.run(timed)["ok"] and "convert" in [n for n, _ in _FakeJob.runs]
    _FakeJob.runs = []
    assert pk.run(fake)["ok"]
    assert "--measured" not in next(cmd for n, cmd in _FakeJob.runs if n == "convert")
    monkeypatch.setattr(pk, "MEASURED", tmp_path / "default.json")  # data-check's default, absent here
    monkeypatch.delenv("MEASURED", raising=False)
    assert pk.measured_file(None) is None
    monkeypatch.setenv("MEASURED", str(measured))
    assert pk.measured_file(None) == measured and pk.measured_file(str(measured)) == measured
    with pytest.raises(pk.StaleError):
        pk.measured_file(str(tmp_path / "absent.json"))  # one named that is not there: a missing input


def test_a_measured_file_of_an_earlier_format_is_refused_naming_the_current_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Lane COSTLOOP (ruling LR-273): the converter reads utsusemi-measured/4 (the run judge's attribution, the misses);
    an earlier file is refused by `run` and by `measured` (data-check.sh asks it before it starts), the message naming
    the current file (the seed: the /3 file the default held)."""
    from utsusemi.cli import cost

    old, new = tmp_path / "measured-v3.json", tmp_path / "measured.json"
    old.write_text('{"format": "utsusemi-measured/3", "runs": []}')
    new.write_text(json.dumps({"format": cost.MEASURED_FORMAT, "runs": []}))
    with pytest.raises(pk.StaleError, match=str(cost.MEASURED_CURRENT)):
        pk.measured_file(str(old))
    assert pk.measured_file(str(new)) == new
    assert pk.main(["measured", str(old)]) == 3 and str(cost.MEASURED_CURRENT) in capsys.readouterr().out
    assert pk.main(["measured", str(new), "--json"]) == 0


def test_run_stops_where_the_package_is_not_written_and_finds_a_smoke_unlike_the_host(fake: pk.Copies) -> None:
    _FakeJob.fail = {"convert"}  # the seed: a conversion that wrote nothing
    doc = pk.run(fake)
    assert not doc["ok"] and "package" in [st["name"] for st in doc["stages"]] and doc["tree"] is None
    assert not any(n in ("hostrun", "smoke") for n, _ in _FakeJob.runs)
    _FakeJob.runs, _FakeJob.fail = [], {"smoke-differs"}  # the seed: the EBOOT's trace leaves the host run's
    doc = pk.run(fake)
    last = doc["stages"][-1]
    assert not doc["ok"] and last["name"] == "smoke-vs-host" and not last["ok"]


def test_a_conversion_with_findings_still_runs_its_checks_and_fails_the_package(fake: pk.Copies) -> None:
    """data-check's conversions exit 1 at the ruled lowering STOPs and write their package all the same: the host run
    and the smoke still run (the r50 chain did), the findings named, the package not ok (real-data run 1, 2026-12-10,
    stopped after the timeline instead)."""
    _FakeJob.fail = {"findings"}
    doc = pk.run(fake)
    names = [st["name"] for st in doc["stages"]]
    assert names[-4:] == ["tree", "hostrun", "smoke", "smoke-vs-host"] and doc["tree"] is not None
    assert not doc["ok"] and doc["convert_findings"] == ["36 failed checks (logs/convert.log)"]


def test_a_stage_lasts_until_its_command_ends_not_until_it_is_waited_for(tmp_path: Path) -> None:
    job = pk.Job("quick", [sys.executable, "-c", "pass"], tmp_path / "quick.log")
    time.sleep(1.0)  # the run waits for it only after a longer stage beside it
    assert job.wait().seconds < 0.9


def test_a_failed_conversion_never_hands_on_the_package_an_earlier_run_left(fake: pk.Copies) -> None:
    assert pk.run(fake)["ok"]
    (fake.inputs / "align" / "pairs.jsonl").write_text("{}\n")  # what the package is made of moved: converted again
    _FakeJob.runs, _FakeJob.fail = [], {"convert"}  # the seed: that conversion fails before it writes anything
    doc = pk.run(fake)
    assert not doc["ok"] and doc["tree"] is None and "hostrun" not in [n for n, _ in _FakeJob.runs]


# ---- the oracle tables (ruling LR-326) ------------------------------------------------------------------------------


def _judged(n: int) -> list[str]:
    """The first `n` tokens the game profile's judgements judge (a census of them passes `commands --check`)."""
    from utsusemi.bgi.profiles.subahibi.judgements import judgements

    return [t for t, j in judgements()["commands"].items() if j.get("meaning")][:n]


def _census(where: str, counts: tuple[int, ...] = (2, 3)) -> dict[str, Any]:
    """A synthetic census of judged commands: tokens of the profile's judgements, names and files our own."""
    commands = [
        {"token": t, "name": f"cmd{i}", "module": "synthmod", "count": n, "files": 1, "table_args": 2, "result": 0}
        | {"params": []}
        for i, (t, n) in enumerate(zip(_judged(len(counts)), counts, strict=True))
    ]
    files = [{"archive": "synthetic.arc", "name": "unit-a", "sha256": "b" * 64}]
    return {"game": where, "sysprg_sha256": "a" * 64, "openbgi": {"commit": "c"}, "commands": commands, "files": files}


def _tables(census: dict[str, Any]) -> dict[str, Any]:
    """coverage.json and evidence.json of `census` as `utsusemi coverage` and `utsusemi evidence` write them (their own
    functions, on no trace: every site of the synthetic file unexecuted)."""
    from utsusemi.bgi import commands, evidence

    sites = {
        int(c["token"], 16): [("synthetic.arc/unit-a", "unit-a", 0x10 * (k + 1)) for k in range(c["count"])]
        for c in census["commands"]
    }
    scan = commands.TraceScan(executed={}, entered={}, traces=("synthetic/trace.jsonl",))
    cov = commands.coverage_from(census, sites, scan)
    return {"coverage.json": cov, "evidence.json": {"traces": [], "commands": evidence.gather([], census)}}


def _out(root: Path, census: dict[str, Any], tables: dict[str, Any] | None = None) -> Path:
    """A DATA_OUT whose JP census folder holds `census` (and `tables`, with stale renderings of an earlier tree)."""
    d = root / pk.CENSUS_DIR
    d.mkdir(parents=True)
    (d / "census.json").write_text(json.dumps(census), encoding="utf-8")
    for name, doc in (tables or {}).items():
        (d / name).write_text(json.dumps(doc), encoding="utf-8")
    if tables:
        (d / "judgements.json").write_text("{}", encoding="utf-8")  # an earlier tree's: never taken
        (d / "commands.json").write_text("{}", encoding="utf-8")
    return root


def test_a_fresh_data_out_without_oracle_from_is_refused_with_the_instruction(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The defect of LR-310: a fresh DATA_OUT has no coverage.json and evidence.json (only the reference traces make
    them), so its command table could never pass; it is refused, before any work and at the step, naming ORACLE_FROM."""
    data = _out(tmp_path / "fresh", _census("/copies/jp"))
    for extra in (["--preflight"], []):
        assert pk.main(["oracle", "--data", str(data), *extra]) == 3
        out = capsys.readouterr().out
        assert "ORACLE_FROM=" in out and "coverage.json" in out and "evidence.json" in out
    assert pk.main(["oracle", "--data", str(tmp_path / "absent"), "--preflight"]) == 3  # a DATA_OUT not made yet
    assert sorted(p.name for p in (data / pk.CENSUS_DIR).iterdir()) == ["census.json"]


def test_a_source_of_the_same_census_lends_its_tables_and_the_table_is_rendered(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """ORACLE_FROM of the same game copy and census (its census.json equal but for the copy's folder): its two tables
    are copied (named with their digests), the command table rendered here from this tree's judgements and checked."""
    from utsusemi.bgi import commands

    lent = _census("/copies/jp")
    source = _out(tmp_path / "earlier", lent, _tables(lent))
    data = _out(tmp_path / "fresh", _census("/copies/moved/jp"))  # the copy moved: the same copy
    args = ["oracle", "--data", str(data), "--from", str(source)]
    assert pk.main([*args, "--preflight"]) == 0
    d, s = data / pk.CENSUS_DIR, source / pk.CENSUS_DIR
    assert not (d / "coverage.json").exists()  # the preflight copies nothing
    capsys.readouterr()
    assert pk.main([*args, "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] and doc["census"] == pk.census_digest(lent) and sorted(doc["copied"]) == sorted(pk.ORACLE)
    for name in pk.ORACLE:
        assert (d / name).read_bytes() == (s / name).read_bytes()
        assert doc["tables"][name] == hashlib.sha256((s / name).read_bytes()).hexdigest()
    assert commands.check(d) == [] and (d / "judgements.json").read_text() == commands.judgements_text()
    assert pk.main([*args, "--json"]) == 0 and json.loads(capsys.readouterr().out)["copied"] == []  # already there
    assert pk.main(["oracle", "--data", str(data)]) == 0  # now its own tables, as any DATA_OUT's


@pytest.mark.parametrize("seed", ["copy", "census", "coverage", "evidence", "held", "itself", "empty"])
def test_a_source_of_another_census_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str], seed: str) -> None:
    """Each seed a source whose tables are not this census's: nothing is copied, no table rendered, exit 3. `copy`:
    another copy (a scenario file's bytes); `census`: another census of it (a command's count); `coverage`, `evidence`:
    a table of another census beside an equal one (a count; a table cut to its top command); `held`: DATA_OUT already
    holds another table (never overwritten); `itself`: ORACLE_FROM names DATA_OUT; `empty`: a source without tables."""
    lent, ours = _census("/copies/jp"), _census("/copies/jp")
    tables = _tables(lent)
    if seed == "copy":
        ours["files"][0]["sha256"] = "c" * 64
    elif seed == "census":
        ours["commands"][1]["count"] += 1
    elif seed == "coverage":
        tables["coverage.json"] = _tables(_census("/copies/jp", (2, 4)))["coverage.json"]
    elif seed == "evidence":
        tables["evidence.json"]["commands"] = tables["evidence.json"]["commands"][:1]
    source = _out(tmp_path / "earlier", lent, {} if seed == "empty" else tables)
    data = _out(tmp_path / "fresh", ours)
    if seed == "itself":
        data = source = _out(tmp_path / "both", lent, tables)
    held = data / pk.CENSUS_DIR / "coverage.json"
    if seed == "held":
        held.write_text(json.dumps(_tables(_census("/copies/jp", (2, 4)))["coverage.json"]), encoding="utf-8")
    before = held.read_bytes() if held.exists() else None
    assert pk.main(["oracle", "--data", str(data), "--from", str(source)]) == 3
    out = capsys.readouterr().out
    second = _judged(2)[1]
    want = {
        "copy": "is not this one (census digest",
        "census": "differing: commands)",
        "coverage": f"(coverage.json: {second} calls_in_game, {second} sites)",
        "evidence": "(evidence.json: 1 command rows against the census's 2)",
        "held": "already holds a coverage.json other than",
        "itself": "names DATA_OUT itself",
        "empty": "has no coverage.json, evidence.json",
    }[seed]
    if seed == "copy":
        assert "differing: files)" in out
    assert "ORACLE_FROM" in out and want in out
    assert (held.read_bytes() if held.exists() else None) == before
    assert seed == "itself" or not (data / pk.CENSUS_DIR / "evidence.json").exists()
    assert not (data / pk.CENSUS_DIR / "commands.md").exists()
    if seed not in ("copy", "census"):  # what the source alone shows is refused before any work
        assert pk.main(["oracle", "--data", str(data), "--from", str(source), "--preflight"]) == 3


def _trace(folder: Path, pace: str) -> None:
    """One synthetic reference trace of `pace` in `folder`: its summary.json names the pace (no game data)."""
    folder.mkdir(parents=True)
    (folder / "summary.json").write_text(json.dumps({"pace": pace}), encoding="utf-8")
    (folder / "trace.jsonl").write_text('{"t0": 0}\n', encoding="utf-8")


def _traced(root: Path, paces: tuple[str, ...] = rt.TRACE_PACES) -> Path:
    """`root`'s JP folder given one reference trace per pace of `paces`, each in a trace folder of its own."""
    for pace in paces:
        _trace(root / rt.TRACES / f"trace-{pace}" / "scene-1", pace)
    return root


def test_the_full_check_takes_the_reference_traces_from_oracle_from_or_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The defect of LR-380: the full data-check's timeline reads the reference's auto and skip traces in DATA_OUT/jp
    (the reference player measures them once; data-check never does), a fresh DATA_OUT holds none, and the lowering
    failed after the hours of the input steps. With --traces (the full check) a DATA_OUT without trace folders takes
    ORACLE_FROM's, cloned, each named with its digest; neither holding a trace of each pace is refused before any work
    and at the step, copying nothing; the inputs alone (no --traces: INPUTS_ONLY) go on without them (ruling LR-378)."""
    lent = _census("/copies/jp")
    bare = _out(tmp_path / "bare", lent, _tables(lent))  # an earlier DATA_OUT with the tables and no trace
    source = _traced(_out(tmp_path / "earlier", lent, _tables(lent)))
    data = _out(tmp_path / "fresh", _census("/copies/moved/jp"))
    for extra in (["--preflight"], []):
        assert pk.main(["oracle", "--data", str(data), "--from", str(bare), "--traces", *extra]) == 3
        out = capsys.readouterr().out
        assert "no auto and skip reference trace" in out and "ORACLE_FROM" in out
        assert not (data / pk.CENSUS_DIR / "coverage.json").exists() and not (data / rt.TRACES / "trace-auto").exists()
    assert pk.main(["oracle", "--data", str(data), "--from", str(bare)]) == 0  # INPUTS_ONLY: no trace needed
    args = ["oracle", "--data", str(data), "--from", str(source), "--traces"]
    assert pk.main([*args, "--preflight"]) == 0 and not (data / rt.TRACES / "trace-auto").exists()  # copies nothing
    capsys.readouterr()
    assert pk.main([*args, "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    names = [f"trace-{pace}" for pace in rt.TRACE_PACES]
    assert doc["ok"] and doc["traces"]["copied"] == names
    for name in names:
        lent_files = sorted(p.relative_to(source / rt.TRACES) for p in (source / rt.TRACES / name).rglob("*"))
        assert sorted(p.relative_to(data / rt.TRACES) for p in (data / rt.TRACES / name).rglob("*")) == lent_files
        assert doc["traces"]["folders"][name] == rt.folder_digest(source / rt.TRACES / name)
    assert not any(p.name.startswith(".") for p in data.iterdir())  # no clone left half made
    assert pk.main([*args, "--json"]) == 0 and json.loads(capsys.readouterr().out)["traces"]["copied"] == []  # its own
    assert pk.main(["oracle", "--data", str(data), "--traces"]) == 0  # without ORACLE_FROM: DATA_OUT's own traces


@pytest.mark.parametrize("seed", ["auto", "skip"])
def test_a_data_out_holding_traces_of_one_pace_is_refused_never_mixed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], seed: str
) -> None:
    """A DATA_OUT whose trace folders hold no trace of a pace the full check reads (`seed`) is refused naming that
    pace, even beside an ORACLE_FROM that holds both: its own traces are never mixed with another run's."""
    lent = _census("/copies/jp")
    source = _traced(_out(tmp_path / "earlier", lent, _tables(lent)))
    data = _traced(_out(tmp_path / "fresh", lent), tuple(p for p in rt.TRACE_PACES if p != seed))
    before = sorted(p.relative_to(data) for p in data.rglob("*"))
    for extra in (["--preflight"], []):
        assert pk.main(["oracle", "--data", str(data), "--from", str(source), "--traces", *extra]) == 3
        assert f"no {seed} reference trace" in capsys.readouterr().out
    assert sorted(p.relative_to(data) for p in data.rglob("*")) == before


def test_data_check_refuses_a_fresh_data_out_before_any_work(tmp_path: Path) -> None:
    """tools/data-check.sh asks the preflight before the OpenBGI build and the inventories: a fresh DATA_OUT without
    ORACLE_FROM, or with one that holds no tables, or (the full check) with one that holds the tables and no reference
    trace, exits 3 with the instruction and writes nothing."""
    copies = {name: tmp_path / name for name in ("GAME_JP", "GAME_EN", "KOHD")}
    for p in copies.values():
        p.mkdir()
    out = tmp_path / "out"
    lent = _census("/copies/jp")
    bare = _out(tmp_path / "bare", lent, _tables(lent))
    env = {k: v for k, v in os.environ.items() if k not in ("ORACLE_FROM", "INPUTS_ONLY")}
    env |= {k: str(v) for k, v in copies.items()} | {"DATA_OUT": str(out), "MEASURED": str(tmp_path / "none.json")}
    script = [str(pk.ROOT / "tools" / "data-check.sh")]
    for extra in ({}, {"ORACLE_FROM": str(tmp_path / "GAME_EN")}, {"ORACLE_FROM": str(bare)}):
        run = subprocess.run(script, env=env | extra, capture_output=True, text=True, timeout=300, check=False)
        assert run.returncode == 3, run.stdout + run.stderr
        assert "ORACLE_FROM=" in run.stdout + run.stderr and not out.exists()
        assert extra.get("ORACLE_FROM") != str(bare) or "no auto and skip reference trace" in run.stdout
