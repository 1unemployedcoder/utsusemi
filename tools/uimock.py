# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The interface mock-ups (ui.md section 2; PLAN Stage 4: the owner approves each screen from its mock-up, then its
look on the PSP): the EN copy's interface art relaid for 480 x 272 (`uimockkit.screens`), drawn by the engine's uimock
EBOOT (engine/tests/psp/uimock, which the gate builds) in PPSSPPHeadless's software renderer, one PNG per screen into
OUT, outside the repository; with --built, instead, the menus as the package holds them (its layout's art items and
sheets, its interface texts, its choices' pictures, its gallery's definition with its thumbnails and viewer pictures;
ruling LR-261) drawn by the runtime's own ui, which the EBOOT boots from the package and brings to each screen through
ui's public calls (`uimockkit.built`: the frame's facts, the gallery's unlocks, the title, a choice opened as play
opens one, pad presses; the save screen's saves and loads run on the emulator's memory stick under OUT), 30 to 36
and 47 to 53, each checked against the same items placed by ui's rules.

    uimock.py --en EN --jp JP --census CENSUS --package PKG --eboot EBOOT.PBP --out OUT [--only NAME] [--built] [--json]

EN and JP are the copies' folders, CENSUS the EN copy's census of its system programs (the folder under
DATA_OUT/en/census/programs/ that holds the system programs' archive), PKG a package's pack folder (its font, pages and
backgrounds); OUT gets each screen's PNG and the archives' indexes (OUT/cache). Each frame is checked: every pixel
outside the texts within 3 levels of the Mac's composite of the same draws, and no text over a picture it was not meant
to lie on (a ui screen: also that ui showed the screen its scenario expects, that the slots it found used are the
mirror's, and that the save screen's snapshot is within a mean of 3 levels of the scene it was taken of, box-filtered
and scaled on the Mac). Prints one line per screen (names of screens, numbers; never a game name), or with --json one
document: {"screens": [{name, ok, equal, worst, inked, loose, overlaps, status}], "ok"}. Exit 0 when every screen was
drawn and checked, 1 otherwise, 2 usage, 3 a missing input."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from utsusemi.bgi import interface
from utsusemi.bgi.picture import png_bytes
from utsusemi.ir.target import Face, TargetFacts
from utsusemi.psp import target as tg
from utsusemi.psp import uiart

from uimockkit import art, built, gallery, run, screens

REPO = Path(__file__).resolve().parent.parent
HEADLESS = REPO / ".tools" / "ppsspp" / "PPSSPPHeadless"
EQUAL_MIN = 0.999  # the share of pixels outside the texts that must equal the composite within 3 levels


def build(
    a: argparse.Namespace, ctx: screens.Ctx, facts: TargetFacts, fonts: Mapping[Face, Path]
) -> list[tuple[run.Screen, frozenset[int]]]:
    """Every screen: the window cases 01 to 04 (the name at the plate size), then the menus; with --built the menus as
    the package holds them, drawn by the runtime's ui, instead."""
    found = screens.backdrops(a.package)
    if len(found) < 4:
        raise art.ArtError("the package holds fewer than four landscape backgrounds")
    bright, dark, mid = found[-1], found[len(found) // 4], found[len(found) // 2]
    if a.built:  # the menus as the package holds them, drawn by ui (ruling LR-261)
        b = built.built(a.package)
        return [(sc, frozenset()) for sc in built.screens(a.package, b, mid) + gallery.screens(a.package, b)]
    relaid = uiart.relaid({r: (v.rgba, v.stretch, v.text) for r, v in interface.pieces(a.en).items()})
    adv = next(r.rgba for r in relaid if r.role == "adv_frame")
    out = screens.window_cases(ctx, facts, fonts, adv, bright, dark)
    save, inside = screens.save_steam(ctx, bright)
    out += [
        (screens.title(ctx), frozenset()),
        (screens.start_menu(ctx, mid), frozenset()),
        (screens.backlog(ctx, screens.adv_pages(a.package, 6)), frozenset()),
        (save, inside),
        (screens.choice(ctx, mid), frozenset()),
        (screens.config(ctx, True), frozenset()),
        (screens.config(ctx, False), frozenset()),
    ]
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    for name in ("--en", "--jp", "--census", "--package", "--eboot", "--out"):
        p.add_argument(name, type=Path, required=True)
    p.add_argument("--headless", type=Path, default=HEADLESS)
    p.add_argument("--only", default="", help="only the screens whose name holds this")
    p.add_argument(
        "--built", action="store_true", help="the menus as the package holds them, drawn by ui (30-36, 47-53)"
    )
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    missing = [str(v) for v in (a.en, a.jp, a.census, a.package, a.eboot, a.headless) if not v.exists()]
    if missing:
        print(f"uimock: missing input: {', '.join(missing)}", file=sys.stderr)
        return 3
    a.out.mkdir(parents=True, exist_ok=True)
    fonts = tg.verified_fonts()
    facts = tg.PspTarget(fonts)
    pics = art.Pictures({"en": art.index(a.en, a.out / "cache" / "en-index.json"),
                         "jp": art.index(a.jp, a.out / "cache" / "jp-index.json")})  # fmt: skip
    texts = run.Texts(facts, fonts)
    ctx = screens.Ctx(pics, a.census, texts, a.package)
    try:
        drawn = build(a, ctx, facts, fonts)
    except art.ArtError as e:
        print(f"uimock: {e}", file=sys.stderr)
        return 1
    font, block = texts.build()
    report = []
    for sc, inside in drawn:
        if a.only and a.only not in sc.name:
            continue
        r = run.run(sc, font, block, a.eboot, a.package, a.headless, a.out / "run")
        over = run.overlaps(sc, inside)
        if sc.slots and r.ok and run.slots_used(r.status) != sc.slots:
            over.append(f"{sc.name}: the slots the EBOOT found used are not the mirror's")
        if r.frame is not None:
            (a.out / f"{sc.name}.png").write_bytes(png_bytes(r.frame))
        ok = r.ok and r.equal >= EQUAL_MIN and r.loose <= run.LOOSE_MEAN and not over
        status = r.status if not r.ok else ""
        report.append(
            {"name": sc.name, "ok": ok, "equal": round(r.equal, 4), "worst": r.worst, "inked": round(r.inked, 4),
             "loose": round(r.loose, 2), "overlaps": over, "status": status}
        )  # fmt: skip
        if not a.json:
            line = f"{sc.name}: {'ok' if ok else 'FAILED'} equal {100 * r.equal:.2f}% worst {r.worst}"
            loose = f" snapshot {r.loose:.1f}" if sc.loose else ""
            print(f"{line} texts {100 * r.inked:.1f}%{loose} overlaps {len(over)} {status}".rstrip())
    every = bool(report) and all(s["ok"] for s in report)
    if a.json:
        print(json.dumps({"screens": report, "ok": every}))
    return 0 if every else 1


if __name__ == "__main__":
    sys.exit(main())
