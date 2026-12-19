# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""`make-psp`: a player's conversion, from his own copies to the memory card's folder (lane PUBLISH; the owner's
decisions of 2026-12-17: a patcher that makes the PSP version from the player's copies, the version «HD + стим» with
a box for the KoHD patch, the version «Стим» from lane ENONLY), with no developer's tool: the dispatch facts, the
skip pacing and the PSP's measured times are the game profile's (bgi.dispatch, bgi.profiles.subahibi.pacing, its
measured.json), the EBOOT is the runtime's product build given to it.

    utsusemi make-psp --version hd+steam --jp DIR --en DIR [--kohd DIR] --out DIR --eboot FILE
                      [--measured FILE] [--fonts DIR] [--cache DIR] [--workers N] [--progress] [--json]

The steps, each one of the converter's own commands on folders under OUT/work (outside the repository):
0. the copies told by the profile's per-file hashes (bgi.copycheck): a wrong copy is refused within seconds;
1. `inventory` of the JP copy; 2. `inventory` of the EN copy (its sounds are the JP copy's);
3. the census's dispatch table from the profile (OUT/work/jp/census/census.json: what pass 1 reads);
4. `align --check --profile-dispatch`: the copies checked against the profile - a JP copy other than the one the
   profile was made from is refused by its key check value, an EN or KoHD copy by its scenario files' hashes, either
   by its decode digest (each failure names its check) - and the texts aligned;
5. `channels` of the JP copy's sounds; 6. `convert` (the profile's pacing and measured times);
7. the card's folder OUT/PSP/GAME/utsusemi: the program and the packs, copied.
Between 0 and 1 the card's program is made (`cli.xmbart`): the EBOOT given (refused unless it is the product build, by
its PARAM.SFO title) under the game's title, with an icon and a background from the copy's title screen, so a copy
without that picture is refused before the long steps.
With --progress every step's start and end is one JSON line on stderr ({"step", "of", "name", "state"}), what the
patcher window shows. Exit 0 made; 1 a step failed or a copy was refused; 2 usage; 3 a missing input."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from . import xmbart
from .convert import FONTS
from .report import Report, UsageError, add_json, path_text

if TYPE_CHECKING:
    from .report import Sub

VERSIONS = ("hd+steam", "steam")
VERSIONS_SHOWN = {"hd+steam": "HD + Steam", "steam": "Steam"}
TITLE = "utsusemi"  # the card's folder under PSP/GAME (engine: us_app_paths)
HD_STEPS = ("identify", "program", "inventory-jp", "inventory-en", "dispatch", "align", "channels", "convert", "card")
STEAM_STEPS = ("identify", "program", "inventory-en", "dispatch", "channels", "convert", "card")  # the EN copy alone
STEPS = HD_STEPS
PROFILE_ROOT: Path | None = None  # the game profile folder (None: bgi.profile.PROFILE_DIR; the tests give their own)
EN_AUDIO = "not consumed: audio comes from JP"  # the EN copy's sounds (data-check's form)

Runner = Callable[[list[str]], Report]


def run_command(argv: list[str]) -> Report:
    """One of the converter's commands, parsed and run as the command line runs it."""
    from . import build_parser

    a = build_parser().parse_args(argv)
    rep: Report = a.fn(a)
    return rep


def census_doc(root: Path, copy: str = "jp") -> common.JsonObject:
    """The census document pass 1 reads (cli.ir.lowered: its dispatch table), from the profile's dispatch facts of the
    copy that is lowered (the JP copy's in the HD mode, the EN copy's in the Steam mode)."""
    from ..bgi import dispatch

    table = dispatch.table(copy, root)
    rows: common.JsonObject = {f"0x{t:03x}": {"args": c.args, "result": c.result} for t, c in sorted(table.items())}
    return {"made_by": "make-psp: the game profile's dispatch facts (bgi.dispatch)", "dispatch_table": rows}


class Progress:
    def __init__(self, on: bool, steps: tuple[str, ...] = HD_STEPS) -> None:
        self.on = on
        self.steps = steps

    def __call__(self, step: int, state: str) -> None:
        if self.on:
            doc = {"step": step + 1, "of": len(self.steps), "name": self.steps[step], "state": state}
            print(json.dumps(doc), file=sys.stderr, flush=True)


def _fresh(out: Path) -> Path:
    out = common.outside_repo(out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise UsageError(f"make-psp: {out} is not an empty folder (give a new one)")
    out.mkdir(parents=True, exist_ok=True)
    return out


def make(a: argparse.Namespace, run: Runner = run_command) -> Report:
    """The steps of the module text; the first that fails ends the conversion with its lines."""
    from ..bgi.profile import PROFILE_DIR
    from ..psp import pbp

    root = PROFILE_ROOT or PROFILE_DIR

    if a.kohd and a.version != "hd+steam":
        raise UsageError("make-psp: the KoHD patch goes only with the HD copy (--version hd+steam)")
    if a.version == "hd+steam" and not a.jp:
        raise UsageError("make-psp: --version hd+steam needs the JP HD copy (--jp)")
    if a.version == "steam" and a.jp:
        raise UsageError("make-psp: --version steam takes the EN Steam copy alone (no --jp)")
    jp = common.existing(a.jp, "the JP HD copy", folder=True) if a.jp else None
    en = common.existing(a.en, "the EN Steam copy", folder=True)
    kohd = common.existing(a.kohd, "the KoHD patch folder", folder=True) if a.kohd else None
    eboot = common.existing(a.eboot, "the EBOOT (the runtime's product build)")
    if why := pbp.check_product(eboot):
        raise UsageError(f"make-psp: {why}")
    measured = common.existing(a.measured or root / "measured.json", "the PSP's measured times")
    if getattr(a, "any_homebrew_version", False) or getattr(a, "fetch_encoders", False):  # a player's encoders
        import os

        from ..common import runner

        if a.any_homebrew_version and a.fetch_encoders:
            raise UsageError("make-psp: --any-homebrew-version or --fetch-encoders, not both")
        os.environ[runner.TOOLS_ENV] = runner.FETCHED if a.fetch_encoders else runner.ANY_HOMEBREW
    out = _fresh(Path(a.out))
    work = out / "work"
    inv_en = work / "en" / "inventory"
    tail = [
        "--measured", str(measured), "--fonts", str(a.fonts), "--out", str(work / "package"),
        *(["--cache", str(a.cache)] if a.cache else []), *(["--workers", str(a.workers)] if a.workers else []),
    ]  # fmt: skip
    made: list[bytes] = []  # the card's program, once its step has run

    def program() -> Report:
        game, facts = (jp, xmbart.JP) if jp is not None else (en, xmbart.EN)
        try:
            made.append(xmbart.program(eboot, game, facts))
        except common.ConverterError as exc:
            return Report(False, {}, (f"refused: {exc}",))
        return Report(True, {}, ("the program under the game's name, its icon and background from the copy",))

    passes: list[tuple[str, list[str] | Callable[[], Report | None]]]
    steps: tuple[str, ...]
    if jp is None:  # the Steam mode: the EN copy alone, its own sound
        steps = STEAM_STEPS
        passes = [
            ("identify", lambda: _identify(a.version, None, en, None, root)),
            ("program", program),
            ("inventory-en", lambda: _steam_inventory(run, en, inv_en, root)),
            ("dispatch", lambda: _write_census(work / "en" / "census", root, "en")),
            ("channels", ["channels", "--inventory", str(inv_en / "inventory.json"), "--game", str(en), "--out",
                          str(work / "channels")]),
            ("convert", ["convert", "--game", str(en), "--census-dir", str(work / "en" / "census"), "--inventory",
                         str(inv_en / "entries.csv"), "--channels", str(work / "channels" / "channels.json"), *tail]),
        ]  # fmt: skip
    else:
        steps = HD_STEPS
        inv_jp = work / "jp" / "inventory"
        passes = [
            ("identify", lambda: _identify(a.version, jp, en, kohd, root)),
            ("program", program),
            ("inventory-jp", ["inventory", "--game", str(jp), "--out", str(inv_jp)]),
            ("inventory-en", ["inventory", "--game", str(en), "--out", str(inv_en), "--skip-audio", EN_AUDIO, "--jp",
                              str(jp)]),
            ("dispatch", lambda: _write_census(work / "jp" / "census", root)),
            ("align", ["align", "--jp", str(jp), "--en", str(en), *(["--kohd", str(kohd)] if kohd else []),
                       "--jp-inventory", str(inv_jp / "inventory.json"),
                       "--en-inventory", str(inv_en / "inventory.json"),
                       "--out", str(work / "align"), "--check", "--profile-dispatch"]),
            ("channels", ["channels", "--inventory", str(inv_jp / "inventory.json"), "--game", str(jp),
                          "--out", str(work / "channels")]),
            ("convert", ["convert", "--game", str(jp), "--en-game", str(en),
                         "--census-dir", str(work / "jp" / "census"),
                         "--inventory", str(inv_jp / "entries.csv"), "--en-inventory", str(inv_en / "entries.csv"),
                         "--align", str(work / "align"), "--channels", str(work / "channels" / "channels.json"),
                         *([] if kohd else ["--no-kohd"]), *tail]),
        ]  # fmt: skip
    progress = Progress(a.progress, steps)
    lines: list[str] = []
    for i, (name, what) in enumerate(passes):
        progress(i, "start")
        rep = what() if callable(what) else run(what)
        if rep is None:
            progress(i, "done")
            continue
        lines += [f"make-psp: {name}: {line}" for line in rep.lines[-3:]]
        if not rep.ok:
            progress(i, "failed")
            failed = tuple(f"make-psp: {name}: {x}" for x in rep.lines)
            return Report(False, _result(out, a, name, None, failed), (*lines, *failed))
        progress(i, "done")
    progress(len(steps) - 1, "start")
    card = _card(out, made[0], work / "package")
    progress(len(steps) - 1, "done")
    lines.append(f"make-psp: copy {path_text(card.parent.parent)} onto the memory card's root (PSP/GAME/{TITLE})")
    return Report(True, _result(out, a, None, card), tuple(lines))


def _identify(version: str, jp: Path | None, en: Path, kohd: Path | None, root: Path) -> Report:
    """The copies told by the profile's per-file hashes before any other step: the mode they make (bgi.copyset: JP and
    EN make the HD mode, EN alone the Steam mode; an unknown or unpatched copy, a set of another mode, refused) and the
    KoHD patch's scene file (bgi.copycheck)."""
    from ..bgi import copycheck, copyset
    from ..bgi.profiles.subahibi.judgements import KOHD_FILE

    want = copyset.Mode.HD if version == "hd+steam" else copyset.Mode.STEAM
    try:
        got = copyset.mode(jp, en, root) if want is copyset.Mode.HD and jp is not None else copyset.mode(en, None, root)
    except copyset.CopyError as exc:
        return Report(False, {}, (f"refused: {exc}",))
    if got is not want:
        return Report(False, {}, (f"refused: the copies make the {got.value} mode, not the {want.value} mode",))
    lines = [f"the copies are the {VERSIONS_SHOWN[version]} version's, as the game profile records them"]
    if kohd is not None:
        v = copycheck.kohd(kohd, root, KOHD_FILE)
        lines.append(v.text("the KoHD patch"))
        if not v.ok:
            return Report(False, {}, tuple(lines))
    return Report(True, {}, tuple(lines))


def _steam_inventory(run: Runner, en: Path, out: Path, root: Path) -> Report:
    """The Steam mode's inventory of the EN copy, every sound decoded: a failure is accepted only as the copy's own
    broken voices, with its pictures decoding as the profile records (bgi.copyset.steam_inventory_problems)."""
    from ..bgi import copyset

    rep = run(["inventory", "--game", str(en), "--out", str(out)])
    if rep.ok:
        return rep
    if problems := copyset.steam_inventory_problems(out, root):
        return Report(False, rep.result, (*rep.lines, *problems))
    return Report(True, rep.result, (*rep.lines[:2], "the only failures are the copy's own broken voices (known)"))


def _write_census(folder: Path, root: Path, copy: str = "jp") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "census.json").open("w", encoding="utf-8") as f:
        common.json_dump(census_doc(root, copy), f)


def _card(out: Path, eboot: bytes, package: Path) -> Path:
    """OUT/PSP/GAME/utsusemi with the program and the packs, copied (a card takes files, not links)."""
    card = out / "PSP" / "GAME" / TITLE
    card.mkdir(parents=True)
    (card / "EBOOT.PBP").write_bytes(eboot)
    for f in sorted(package.glob("*.usp")):
        shutil.copyfile(f, card / f.name)
    return card


def _result(
    out: Path, a: argparse.Namespace, failed: str | None, card: Path | None, problems: tuple[str, ...] = ()
) -> common.JsonObject:
    files = sorted(card.iterdir()) if card is not None else []
    return {
        "version": a.version,
        "kohd": bool(a.kohd),
        "out": path_text(out),
        "failed_step": failed,
        "card": path_text(card) if card is not None else None,
        "card_files": len(files),
        "card_bytes": sum(f.stat().st_size for f in files),
        "problems": list(problems),  # the failing step's lines (a refusal names its check): what the patcher shows
    }


def cmd_make_psp(a: argparse.Namespace) -> Report:
    return make(a)


def add_make_psp(sub: Sub) -> None:
    s = sub.add_parser("make-psp", help="a player's conversion: his copies to the memory card's folder")
    s.add_argument(
        "--version", required=True, choices=VERSIONS, help="hd+steam (the JP HD copy and the EN Steam copy) or steam"
    )
    s.add_argument("--jp", help="the JP HD copy's folder (hd+steam only)")
    s.add_argument("--en", required=True, help="the EN Steam copy's folder")
    s.add_argument("--kohd", help="the KoHD patch folder (optional, hd+steam only)")
    s.add_argument(
        "--out", required=True, help="a new folder (outside the repository): OUT/PSP/GAME/utsusemi and OUT/work"
    )
    s.add_argument("--eboot", required=True, help="the runtime's product build (EBOOT.PBP; make -C engine)")
    s.add_argument("--measured", help="the PSP's measured times (default: the game profile's measured.json)")
    s.add_argument("--fonts", default=str(FONTS), help="the pinned fonts' folder")
    s.add_argument("--cache", help="the encoding cache's folder (default: OUT/work/package/cache)")
    s.add_argument("--workers", type=int, help="encoding processes (default: half the CPU count)")
    s.add_argument("--progress", action="store_true", help="each step's start and end as a JSON line on stderr")
    s.add_argument(
        "--fetch-encoders",
        action="store_true",
        help="fetch ffmpeg, lame and x264 from their publishers' pinned builds into the user's data folder (Windows; "
        "each kept only at its SHA-256, its licence notice shown and kept)",
    )
    s.add_argument(
        "--any-homebrew-version",
        action="store_true",
        help="take Homebrew's ffmpeg, lame and x264 at any version (the manifest records it), not only the pins",
    )
    add_json(s)
    s.set_defaults(fn=cmd_make_psp)
