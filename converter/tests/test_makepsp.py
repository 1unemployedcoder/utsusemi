# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""`utsusemi make-psp` (lane PUBLISH) and what it reads from the game profile instead of the reference tools, on
synthetic inputs: the steps run in order as the converter's own commands with the arguments data-check gives them,
the card's folder holds the product EBOOT and the packs as copies, a failing step (a refused copy) ends the run with
its lines and no card, the refusals (the Steam-only version until lane ENONLY, KoHD without HD, an EBOOT that is not
the product build, an output folder in use), --progress's lines; the dispatch facts (the module hashed, nothing else
of the scan), the PBP's PARAM.SFO title, the measured times' shipped form read back as the tools' form."""

from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path
from typing import Any

import pytest

from utsusemi.bgi import assets, dispatch, profile_schema
from utsusemi.bgi.openbgi import Command
from utsusemi.cli import cost, makepsp
from utsusemi.cli.report import Report, UsageError
from utsusemi.common import name_hash
from utsusemi.psp import pbp


def sfo(entries: dict[str, str]) -> bytes:
    """A PARAM.SFO of text entries (synthetic)."""
    keys = b"".join(k.encode() + b"\x00" for k in entries)
    vals = [v.encode() + b"\x00" for v in entries.values()]
    key_start = 20 + 16 * len(entries)
    data_start = key_start + len(keys) + (-len(keys)) % 4
    index, k_off, d_off = b"", 0, 0
    for k, v in zip(entries, vals, strict=True):
        index += struct.pack("<HHIII", k_off, pbp.UTF8, len(v), len(v), d_off)
        k_off, d_off = k_off + len(k) + 1, d_off + len(v)
    head = b"\x00PSF" + struct.pack("<IIII", 0x0101, key_start, data_start, len(entries))
    return head + index + keys + b"\x00" * ((-len(keys)) % 4) + b"".join(vals)


def eboot(path: Path, title: str) -> Path:
    """A PBP whose PARAM.SFO names `title`, its other parts empty."""
    param = sfo({"CATEGORY": "MG", "TITLE": title})
    offsets = [40, 40 + len(param), *[40 + len(param)] * 6]
    path.write_bytes(b"\x00PBP" + struct.pack("<I", 0x10000) + struct.pack("<8I", *offsets) + param + b"\x00" * 8)
    return path


def test_the_pbp_title_tells_the_product_build(tmp_path: Path) -> None:
    good = eboot(tmp_path / "a.pbp", pbp.PRODUCT_TITLE)
    assert pbp.param_sfo(good)["TITLE"] == pbp.PRODUCT_TITLE and pbp.check_product(good) is None
    why = pbp.check_product(eboot(tmp_path / "b.pbp", "Utsusemi (frame counter)"))
    assert why is not None and "not the runtime's product build" in why
    (tmp_path / "c.pbp").write_bytes(b"MZ" + b"\x00" * 64)
    assert "not a PBP" in str(pbp.check_product(tmp_path / "c.pbp"))


def _tables() -> dict[str, dict[int, Command]]:
    jp = {
        0x10: Command(0x10, "zqsystem", "zqlabel", 2, 1, 0x1234, ("p", "q")),
        0x48: Command(0x48, "zqsound", "x", 0, 0, 7, ()),
    }
    en = {0x10: Command(0x10, "zqsystem", "zqlabel", 3, 1, 0x1234, ())}
    return {"jp": jp, "en": en}


def test_the_dispatch_facts_keep_token_module_hash_args_result_only(tmp_path: Path) -> None:
    doc: Any = dispatch.document(_tables())
    assert profile_schema.validate("dispatch.json", doc) == []
    text = json.dumps(doc)
    assert not any(s in text for s in ("zqsystem", "zqlabel", "4660", '"p"'))  # no name, label, address, parameter
    assert doc["jp"] == [[0x10, name_hash("zqsystem"), 2, 1], [0x48, name_hash("zqsound"), 0, 0]]
    (tmp_path / dispatch.FILE).write_text(json.dumps(doc), encoding="ascii")
    back = dispatch.table("en", tmp_path)
    assert {t: (c.args, c.result) for t, c in back.items()} == {0x10: (3, 1)} and back[0x10].name == ""
    assert makepsp.census_doc(tmp_path)["dispatch_table"] == {
        "0x010": {"args": 2, "result": 1},
        "0x048": {"args": 0, "result": 0},
    }
    bad = {**doc, "jp": [[0x48, name_hash("zqsound"), 0, 0], [0x10, name_hash("zqsystem"), 2, 1]]}
    assert profile_schema.validate("dispatch.json", bad) == ["jp: tokens not in order, or one repeated"]
    assert profile_schema.validate("dispatch.json", {**doc, "jp": [[0x10, "zqsystem", 2, 1]]})  # a name, not a hash


def test_the_shipped_measured_times_read_back_as_the_tools_form() -> None:
    site: dict[str, Any] = {"file_hash": "0123456789abcdef", "src": 64, "p99_ms": 4.5, "ge_p99_ms": None, "frames": 9}
    site |= {"missed": 1}
    site |= {"ge_missed": 0, "ge_missed_ms": None, "ge_frames": 9}
    run: dict[str, Any] = {"run": "20261201-101010-wq1", "sites": [site], "moved": [["0" * 16, "1" * 16, "2" * 16]]}
    run["factors"] = []
    doc: Any = {"format": cost.MEASURED_FORMAT, "runs": [run], "bands": {"plain": [-0.1, 1.2]}, "calibration": {}}
    shipped: Any = cost.compact(doc)
    assert profile_schema.validate("measured.json", shipped) == []
    back: Any = cost.expanded(shipped)
    assert isinstance(back, dict) and back["bands"] == doc["bands"]
    assert back["runs"][0]["sites"] == [{k: v for k, v in site.items() if k != "ge_frames"}]
    assert profile_schema.validate("measured.json", {**shipped, "rows": [[1, *shipped["rows"][0][1:]]]})  # no run 1


class Steps:
    """A runner standing for the converter's commands: it records each command line and writes what the next step
    reads (the convert step: two packs)."""

    def __init__(self, fail: str | None = None) -> None:
        self.argv: list[list[str]] = []
        self.fail = fail

    def __call__(self, argv: list[str]) -> Report:
        self.argv.append(argv)
        if argv[0] == self.fail:
            return Report(False, {}, ("align: FAIL wrong copy: this JP copy's profile key check value is x",))
        if argv[0] == "convert":
            pkg = Path(argv[argv.index("--out") + 1])
            pkg.mkdir(parents=True)
            for n in ("script00.usp", "pack01.usp"):
                (pkg / n).write_bytes(n.encode())
            (pkg / "manifest.json").write_text("{}", encoding="utf-8")
        return Report(True, {}, (f"{argv[0]}: ok",))


def _args(tmp_path: Path, **over: object) -> argparse.Namespace:
    for d in ("jp", "en", "kohd"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    base: dict[str, object] = {
        "version": "hd+steam",
        "jp": str(tmp_path / "jp"),
        "en": str(tmp_path / "en"),
        "kohd": str(tmp_path / "kohd"),
        "out": str(tmp_path / "out"),
        "eboot": str(eboot(tmp_path / "EBOOT.PBP", pbp.PRODUCT_TITLE)),
        "measured": str(tmp_path / "measured.json"),
        "fonts": str(tmp_path / "fonts"),
        "cache": None,
        "workers": None,
        "progress": True,
    }
    (tmp_path / "measured.json").write_text("{}", encoding="utf-8")
    return argparse.Namespace(**(base | over))


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> None:
    """The copies taken as the profile's (the identity step has its own tests below)."""
    monkeypatch.setattr(makepsp, "_identify", lambda jp, en, kohd, root: Report(True, {}, ("identify: ok",)))


def test_the_steps_run_in_order_and_the_card_holds_copies(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], told: None
) -> None:
    steps = Steps()
    rep = makepsp.make(_args(tmp_path), steps)
    assert rep.ok, rep.lines
    assert [a[0] for a in steps.argv] == ["inventory", "inventory", "align", "channels", "convert"]
    align = steps.argv[2]
    assert "--check" in align and "--profile-dispatch" in align and align[align.index("--kohd") + 1].endswith("kohd")
    assert steps.argv[1][steps.argv[1].index("--skip-audio") + 1] == makepsp.EN_AUDIO
    conv = steps.argv[4]
    assert conv[conv.index("--measured") + 1].endswith("measured.json") and "--traces" not in conv
    card = tmp_path / "out" / "PSP" / "GAME" / "utsusemi"
    assert sorted(p.name for p in card.iterdir()) == ["EBOOT.PBP", "pack01.usp", "script00.usp"]
    assert not any(p.is_symlink() for p in card.iterdir())
    assert pbp.check_product(card / "EBOOT.PBP") is None
    census = json.loads((tmp_path / "out" / "work" / "jp" / "census" / "census.json").read_text(encoding="utf-8"))
    assert census["dispatch_table"]  # the real profile's dispatch facts
    lines = [json.loads(x) for x in capsys.readouterr().err.splitlines()]
    assert [(x["name"], x["state"]) for x in lines][:3] == [
        ("identify", "start"),
        ("identify", "done"),
        ("inventory-jp", "start"),
    ]
    assert lines[-1] == {"step": 8, "of": 8, "name": "card", "state": "done"}
    assert rep.result["card_files"] == 3


def test_hd_without_kohd_converts_without_the_kohd_chapter(tmp_path: Path, told: None) -> None:
    """The owner's design (ruling LR-348): without the KoHD box the KoHD chapter is absent - the conversion is told so
    (`convert --no-kohd`: its files not lowered, no title button, the text pass's KoHD counts not compared) and the
    alignment runs without the patch."""
    steps = Steps()
    rep = makepsp.make(_args(tmp_path, kohd=None, progress=False), steps)
    assert rep.ok, rep.lines
    align, conv = steps.argv[2], steps.argv[4]
    assert "--kohd" not in align and "--no-kohd" in conv
    steps = Steps()
    assert makepsp.make(_args(tmp_path / "b", progress=False), steps).ok
    assert "--no-kohd" not in steps.argv[4]


def test_the_text_pass_leaves_the_kohd_counts_out_only_without_the_patch() -> None:
    """Without the patch the KoHD files are not lowered and the summary has no KoHD part: those two counts are not
    compared and every other one is; with the patch a summary without its KoHD part is a failure, as before."""
    from types import SimpleNamespace

    from utsusemi.cli import textlayout

    texts: Any = SimpleNamespace(by_id={}, unmatched=[])
    msg = dict.fromkeys(("jp_units_1:1", "jp_units_n:m", "jp_only", "en_only"), 0)
    summary: Any = {"by_kind": {"aligned/msg": msg}}
    doc, bad = textlayout.cross_check(texts, textlayout.kohd_classes(), summary, kohd=False)
    assert bad == [] and doc["kohd_file"] == "absent: no KoHD patch" and doc["en"] == {"pass": 0, "alignment": 0}
    with pytest.raises(KeyError):
        textlayout.cross_check(texts, textlayout.kohd_classes(), summary, kohd=True)
    summary["by_kind"]["aligned/msg"]["jp_only"] = 2
    assert textlayout.cross_check(texts, textlayout.kohd_classes(), summary, kohd=False)[1] == [
        "text: jp_fallback_and_blank: the pass has 0, the alignment summary 2"
    ]


def test_without_kohd_the_chapter_has_no_entry() -> None:
    from utsusemi.bgi.lower import Game
    from utsusemi.bgi.profiles.subahibi.judgements import KOHD_CROSS_FILES, KOHD_FILE
    from utsusemi.cli import ir

    game = Game({}, (), (), ("main", "zqextra"), {}, entry="main", extra="zqextra")
    got = ir.without_kohd(game)
    assert got.extra == "" and got.roots == game.roots and got.entry == "main"
    assert frozenset({KOHD_FILE, *KOHD_CROSS_FILES}) == ir.KOHD_CHAPTER


def test_a_refused_copy_ends_the_run_with_its_check_and_no_card(tmp_path: Path, told: None) -> None:
    rep = makepsp.make(_args(tmp_path, progress=False), Steps(fail="align"))
    assert not rep.ok and rep.result["failed_step"] == "align" and rep.result["card"] is None
    assert any("wrong copy" in line for line in rep.lines)
    assert not (tmp_path / "out" / "PSP").exists()


@pytest.mark.parametrize(
    ("over", "why"),
    [
        ({"version": "steam", "jp": None, "kohd": None}, "lane ENONLY"),
        ({"version": "steam", "jp": None}, "lane ENONLY"),
        ({"jp": None}, "needs the JP HD copy"),
    ],
)
def test_the_refusals(tmp_path: Path, over: dict[str, object], why: str) -> None:
    with pytest.raises(UsageError, match=why):
        makepsp.make(_args(tmp_path, **over), Steps())


def test_a_frame_counter_eboot_and_a_used_folder_are_refused(tmp_path: Path) -> None:
    perf = eboot(tmp_path / "perf.pbp", "Utsusemi (frame counter)")
    with pytest.raises(UsageError, match="not the runtime's product build"):
        makepsp.make(_args(tmp_path, eboot=str(perf)), Steps())
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x").write_text("x", encoding="utf-8")
    with pytest.raises(UsageError, match="not an empty folder"):
        makepsp.make(_args(tmp_path), Steps())


KOHD_PAYLOAD = b"zq synthetic scene"
KOHD_SHA = __import__("hashlib").sha256(KOHD_PAYLOAD).hexdigest()


def _profile(root: Path) -> Path:
    """A synthetic profile's alignment tables: two JP files, one with an EN side, the KoHD scene file's table."""
    for side, rows in (
        ("en", [("a" * 16, "1" * 64, "2" * 64), ("b" * 16, "3" * 64, None)]),
        ("kohd", [("c" * 16, "4" * 64, None)]),
    ):
        (root / "alignment" / side).mkdir(parents=True, exist_ok=True)
        for f, jp, en in rows:
            doc = {"file": f, "jp_sha256": jp} | ({"en_sha256": en} if side == "en" else {"kohd_sha256": KOHD_SHA})
            (root / "alignment" / side / f"{f}.json").write_text(json.dumps(doc), encoding="ascii")
    return root


def test_a_wrong_copy_is_refused_before_any_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The red-first seed of the up-front check: an EN copy with one scenario file of another payload is refused by
    the profile's per-file hashes before the inventories run (the hashes named, never a file's name)."""
    from utsusemi.bgi import copycheck

    root = _profile(tmp_path / "profile")
    copies = {"jp": {"a" * 16: "1" * 64, "b" * 16: "3" * 64}, "en": {"a" * 16: "9" * 64}}
    monkeypatch.setattr(copycheck, "found", lambda game: copies[Path(game).name])
    patch = tmp_path / "scene.bin"
    patch.write_bytes(KOHD_PAYLOAD)
    monkeypatch.setattr(assets, "named", lambda folder, h: patch)
    monkeypatch.setattr(makepsp, "PROFILE_ROOT", root, raising=False)
    steps = Steps()
    rep = makepsp.make(_args(tmp_path, progress=False), steps)
    assert not rep.ok and rep.result["failed_step"] == "identify" and steps.argv == []
    assert any("1 differ (" + "a" * 16 + ")" in line for line in rep.lines), rep.lines


def test_the_profiles_per_file_hashes_tell_each_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from utsusemi.bgi import copycheck

    root = _profile(tmp_path / "profile")
    jp, en, kohd = copycheck.expected(root)
    assert (
        jp == {"a" * 16: "1" * 64, "b" * 16: "3" * 64} and en == {"a" * 16: "2" * 64} and kohd == {"c" * 16: KOHD_SHA}
    )
    v = copycheck.compare("en", en, {"a" * 16: "2" * 64, "d" * 16: "0" * 64})
    assert not v.ok and v.extra == ("d" * 16,) and "1 extra" in v.text("the EN copy")
    assert copycheck.compare("jp", jp, dict(jp)).ok
    (tmp_path / "kohd").mkdir()
    monkeypatch.setattr(assets, "named", lambda folder, h: None)
    monkeypatch.setattr(copycheck, "found", lambda game: dict(jp) if Path(game).name == "jp" else dict(en))
    got = copycheck.check(tmp_path / "jp", tmp_path / "en", tmp_path / "kohd", root, "c" * 16)
    assert [(v.copy, v.ok) for v in got] == [("jp", True), ("en", True), ("kohd", False)]
    assert got[2].missing == ("c" * 16,)


def test_a_check_without_kohd_compares_every_table_but_their_kohd_parts(tmp_path: Path) -> None:
    """align --check without the patch (cli.data): the summary's KoHD figures and the UI list's KoHD choice are the
    profile's own in the comparison, each in its place; everything else is this run's."""
    from utsusemi.cli import data

    (tmp_path / "alignment").mkdir()
    (tmp_path / "alignment" / "summary.json").write_text(json.dumps({"a": 1, "kohd": {"n": 2}}), encoding="ascii")
    (tmp_path / "ui.json").write_text(json.dumps({"x": 1, "kohd_choice": [3], "y": 2}), encoding="ascii")
    got = data._with_kohd_of({"a": 5}, tmp_path, "alignment/summary.json", "kohd")
    assert list(got.items()) == [("a", 5), ("kohd", {"n": 2})]
    got = data._with_kohd_of({"x": 9, "kohd_choice": [], "y": 2}, tmp_path, "ui.json", "kohd_choice")
    assert list(got.items()) == [("x", 9), ("kohd_choice", [3]), ("y", 2)]
    assert data.KOHD_PARTS == (("alignment/summary.json", "kohd"), ("ui.json", "kohd_choice"))
