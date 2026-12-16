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

from utsusemi.bgi import dispatch, profile_schema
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
        (tmp_path / d).mkdir(exist_ok=True)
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


def test_the_steps_run_in_order_and_the_card_holds_copies(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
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
    assert [(x["name"], x["state"]) for x in lines][:2] == [("inventory-jp", "start"), ("inventory-jp", "done")]
    assert lines[-1] == {"step": 7, "of": 7, "name": "card", "state": "done"}
    assert rep.result["card_files"] == 3


def test_hd_without_kohd_is_refused_before_any_step(tmp_path: Path) -> None:
    """The text pass needs the KoHD files' alignment (textlayout.cross_check): until it does not, the run is refused at
    once rather than after its inventories."""
    steps = Steps()
    with pytest.raises(UsageError, match="without the KoHD patch is not in this build yet"):
        makepsp.make(_args(tmp_path, kohd=None, progress=False), steps)
    assert steps.argv == []


def test_a_refused_copy_ends_the_run_with_its_check_and_no_card(tmp_path: Path) -> None:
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
