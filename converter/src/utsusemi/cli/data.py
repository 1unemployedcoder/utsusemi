# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Commands over both copies and the Stage 1 outputs: `align` (the command that writes the profile's tables into
the repository, each validated first, docs/design/style.md P-REPO-1; the decode digests of decode.json come from the
two copies' inventories, and one that differs from the recorded digest is re-recorded only with
--accept-decode-change, INV-CONV-5; the framing hints of hints.json from `utsusemi lower`'s list of shown pictures,
--shown, else kept as recorded) and `channels` (the channel measurements of the copy's sounds, pass 7's input)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import jsonout
from .report import Report, UsageError, add_json, path_text

if TYPE_CHECKING:
    from ..bgi.align import Result
    from ..bgi.decode_digest import CopyDigest
    from ..bgi.picture_sources import Source
    from ..bgi.profile import ProfileKey
    from ..bgi.ui import Pictures
    from .report import Sub

CHANNELS = "channels.json"  # the channel measurements of the copy's sounds (utsusemi.bgi.channels)
DECODE_TABLE = "decode.json"  # the decode digests of the copies (utsusemi.bgi.decode_digest)
HINTS_TABLE = "hints.json"  # the framing hints of the shown pictures (utsusemi.bgi.hints)


def _skipped(root: Path, from_profile: bool, no_kohd: bool) -> frozenset[str]:
    """The profile's tables a check makes no copy of (see `_drift`): the dispatch facts it read from the profile, and
    without the KoHD patch its tables."""
    from ..bgi import dispatch, profile

    out = {dispatch.FILE} if from_profile else set()
    if no_kohd:
        out |= {profile.rel(p, root) for p in profile.files(root) if p.parent.name == "kohd"}
    return frozenset(out)


# the parts of a table only the KoHD patch gives: the summary's KoHD figures, the UI list's KoHD choice
KOHD_PARTS = (("alignment/summary.json", "kohd"), ("ui.json", "kohd_choice"))


def _with_kohd_of(doc: common.JsonObject, root: Path, rel: str, key: str) -> common.JsonObject:
    """This run's table `rel` with the profile's KoHD part `key` (a check without the patch compares the rest): in
    its place when the run's table has the key, else last, where a run with the patch puts it (bgi.align.run)."""
    p = root / rel
    have = json.loads(p.read_text(encoding="ascii")) if p.is_file() else {}
    if not (isinstance(have, dict) and key in have):
        return {k: v for k, v in doc.items() if k != key}
    if key in doc:
        return {k: (have[key] if k == key else v) for k, v in doc.items()}
    return {**doc, key: have[key]}


def _published_check(root: Path) -> str | None:
    """The key check value the profile in `root` was built with (alignment/summary.json), if any."""
    p = root / "alignment" / "summary.json"
    v = json.loads(p.read_text(encoding="ascii")).get("profile_key_check") if p.is_file() else None
    return v if isinstance(v, str) else None


def _own(tables: dict[str, common.JsonObject], root: Path) -> tuple[list[str], set[str]]:
    """(problems, align's files there) of the tables of this alignment and the profile folder against the declared
    writers (profile_schema.TABLES, ruling LR-366): a table align made that is declared another writer's, a file no
    writer declares; the tables of other writers are theirs to compare and remove, never align's."""
    from ..bgi import profile, profile_schema

    bad = [
        f"{rel}: align made it, but its declared writer is {profile_schema.writer(rel) or 'none'}"
        for rel in sorted(tables)
        if profile_schema.writer(rel) != profile_schema.ALIGN
    ]
    have = {profile.rel(p, root) for p in profile.files(root) if p.suffix == ".json"}
    bad += [
        f"{rel}: no declared writer (no command writes it; utsusemi.bgi.profile_schema.TABLES)"
        for rel in sorted(have)
        if profile_schema.writer(rel) is None
    ]
    return bad, {rel for rel in have if profile_schema.writer(rel) == profile_schema.ALIGN}


def _drift(
    tables: dict[str, common.JsonObject],
    root: Path,
    key_check: str,
    digests: dict[str, CopyDigest],
    skipped: frozenset[str] = frozenset(),
) -> tuple[list[str], str]:
    """(problems, copy check) of the profile folder against the tables of this alignment (`--check`): a wrong
    copy (the profile's key check value is not this JP copy's: nothing else is compared, "wrong_copy") or a
    drift of the same copy (a table not current, "same_copy"); a decode digest that differs is named with
    its copy and both values (INV-CONV-5). `skipped`: the profile's tables this run does not make (a player's
    conversion: the dispatch facts it read, the KoHD tables without the KoHD patch), whose absence is no drift."""
    from ..bgi import decode_digest, profile

    have = _published_check(root)
    if have != key_check:
        return [
            f"wrong copy: this JP copy's profile key check value is {key_check}, the profile's is "
            f"{have or 'missing'}; the profile was built from other scenario files, so no table is compared"
        ], "wrong_copy"
    bad, have_files = _own(tables, root)
    for rel, doc in sorted(tables.items()):
        p = root / rel
        if p.is_file() and p.read_text(encoding="ascii") == profile.dumps(doc):
            continue
        recorded = json.loads(p.read_text(encoding="ascii")) if p.is_file() else None
        found = decode_digest.differences(recorded, digests) if rel == DECODE_TABLE else []
        bad += found or [f"{rel} drifted: not what this copy aligns to (run `utsusemi align` without --check)"]
    bad += [f"{rel} drifted: not written by this alignment" for rel in sorted(have_files - set(tables) - skipped)]
    return bad, "same_copy"


def _decode_digests(a: argparse.Namespace, jp: Path, en: Path) -> dict[str, CopyDigest]:
    """The decode digest of each copy from its inventory (decode_digest.from_inventory: an inventory of that
    folder, complete, decoded by the extension loaded now)."""
    from ..bgi import decode_digest

    return {
        "jp": decode_digest.from_inventory(common.existing(a.jp_inventory, "inventory.json of the JP copy"), jp),
        "en": decode_digest.from_inventory(common.existing(a.en_inventory, "inventory.json of the EN copy"), en),
    }


def _decode_changes(root: Path, digests: dict[str, CopyDigest], accept: bool) -> list[str]:
    """Write mode (INV-CONV-5): a decode digest decode.json already records that differs from this decoder's
    is not re-recorded - the copy and both values - unless `accept` (--accept-decode-change: the decoder's
    output changed on purpose); a first write (no decode.json yet) records it."""
    from ..bgi import decode_digest

    p = root / DECODE_TABLE
    if accept or not p.is_file():
        return []
    found = decode_digest.differences(json.loads(p.read_text(encoding="ascii")), digests)
    return [f"{d}; not re-recorded: if the change is on purpose, run align with --accept-decode-change" for d in found]


def _misfits(path: str | None, root: Path) -> set[tuple[str, str]]:
    """The placement check's misfits (the hashes of the lookup group and label) that pictures.json lists for review
    (`placement`): those of `--placements` (`utsusemi lower`'s placements.json: the check's result, recorded), else the
    ones the profile's pictures.json already lists (kept, as decode.json keeps its digests)."""
    from ..bgi import picture_choices as pc
    from .placement import PLACEMENTS_FORMAT

    if path is not None:
        doc = json.loads(common.existing(path, "placements.json of `utsusemi lower`").read_text(encoding="utf-8"))
        rows = doc.get("rows") if isinstance(doc, dict) and doc.get("format") == PLACEMENTS_FORMAT else None
        if not isinstance(rows, list):
            raise common.ConverterError(f"{path} is not a {PLACEMENTS_FORMAT} document")
        return {(str(r[0]), str(r[1])) for r in rows}
    if not (root / pc.TABLE).is_file():
        return set()
    return {(str(r[pc.GROUP]), str(r[pc.NAME])) for r in pc.rows(root)[1] if r[pc.REVIEW] == "placement"}


def _sources(
    a: argparse.Namespace, root: Path, copies: tuple[Path, Path], pictures: tuple[Pictures, Pictures], key: ProfileKey
) -> tuple[tuple[Source, ...], list[str]]:
    """The source of every picture that differs between the copies (pictures.json's rows) and the problems: the
    classifier's (`picture_sources`), the placement check's misfits, the interface's layout over the pictures it lays
    out, and the owner's choices the profile holds over them all."""
    from ..bgi import interface, picture_choices, picture_sources, ui
    from ..bgi.profiles.subahibi.interface import SYSTEM_ARCHIVE

    bad = []
    found = picture_sources.classify_copies(*copies, ui.differing(*pictures), key)
    found, unmatched = picture_sources.placed(picture_sources.awaiting_layout(found), _misfits(a.placements, root))
    if unmatched and a.placements:
        bad.append(f"placements: {unmatched} misfits name no picture whose decision takes the EN picture")
    found = picture_sources.laid_out(found, interface.drawn_names(), SYSTEM_ARCHIVE)
    table = root / picture_choices.TABLE
    found, lost = picture_sources.chosen(found, picture_choices.read(root) if table.is_file() else {})
    if lost:
        bad.append(
            f"{picture_choices.TABLE}: {lost} of the owner's choices names no picture that differs between these "
            "copies; not dropped: take it back on the picture-review page or give the copies it was made on"
        )
    return found, bad


def _publishable(tables: dict[str, common.JsonObject], root: Path, res: Result) -> tuple[list[str], int]:
    """(problems, profile strings matching a game text) of the tables about to be written and of the profile
    folder as it is, before anything is written: a table that is not content-free (its schema), a piece of
    a secret of the profile key in a table or a file (docs/design/profile.md section 3), a string of the
    profile's sources whose keyed hash a table holds (a quoted game text, section 2), a profile string that
    is (or holds) a game text."""
    from ..bgi import profile, profile_schema

    bad = []
    for rel, doc in tables.items():
        bad += [f"{rel} is not content-free: {err}" for err in profile_schema.validate(rel, doc)[:3]]
    blobs = [(f"{rel} (as written)", profile.dumps(doc).encode("utf-8")) for rel, doc in sorted(tables.items())]
    blobs += [(profile.rel(p, root), p.read_bytes()) for p in profile.files(root)]
    forms = profile.secret_forms(res.jp_files)
    bad += [f"{hit} (a secret of the profile key in a published file)" for hit in profile.find_secrets_in(forms, blobs)]
    bad += [
        f"{at}: a string of the profile's sources is a game text (its keyed hash is in a table)"
        for at in profile.hashed_quotations(res.key, tables.values(), root)
    ]
    strings = profile.literals(root) + profile.literals(root, tables)
    hits = profile.find_text(strings, res.texts())
    bad += [f"a profile string matches a game text: {s_[:60]!r}" for s_, _t in hits[:10]]
    return bad, len(hits)


def _write(tables: dict[str, common.JsonObject], root: Path, own: set[str]) -> None:
    """The tables into the profile folder (each validated again by the writer), align's stale tables (`own`, of
    `_own`: of files the copies no longer have) removed."""
    from ..bgi import profile

    for rel, doc in tables.items():
        profile.write(rel, doc, root)
    for rel in sorted(own - set(tables)):
        (root / rel).unlink()


def _hints(
    a: argparse.Namespace,
    root: Path,
    copies: tuple[Path, Path],
    pictures: tuple[Pictures, Pictures, list[Source]],
    key: ProfileKey,
) -> tuple[common.JsonObject | None, common.JsonObject | None]:
    """hints.json and its counts per picture category: with --shown, the shown pictures scanned now
    (utsusemi.bgi.hints); without it, the profile's table as recorded (None when there is none) and no counts."""
    from ..bgi import hints

    if a.shown is None:
        p = root / HINTS_TABLE
        doc = json.loads(p.read_text(encoding="ascii")) if p.is_file() else None
        return (doc if isinstance(doc, dict) else None), None
    shown = hints.read_shown(common.existing(a.shown, "shown.json of `utsusemi lower`"))
    jp_pics, en_pics, sources = pictures
    todo = hints.jobs(shown, jp_pics, en_pics, sources, key)
    rows = hints.run(todo, *copies)
    counts = hints.counts(rows, {hints.key_hash(j.key): j.category for j in todo})
    return hints.document(rows), counts


def _texts_out(out: Path, res: Result, ui_doc: common.JsonObject) -> None:
    """The outputs that carry game text, all outside the repository."""
    from ..bgi import align, ui

    out.mkdir(parents=True, exist_ok=True)
    with (out / "pairs.jsonl").open("w", encoding="utf-8") as f:
        for pair in res.pairs:
            f.write(json.dumps(pair.to_json(), ensure_ascii=False) + "\n")
    with (out / "cross-file.jsonl").open(
        "w", encoding="utf-8"
    ) as f:  # the files aligned across files, with the KoHD English
        for pair in res.cross_pairs:
            f.write(json.dumps(pair.to_json(), ensure_ascii=False) + "\n")
    (out / "alignment.md").write_text(align.render_markdown(res), encoding="utf-8")
    (out / "ui.md").write_text(ui.render_markdown(ui_doc, res), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(res.summary, indent=1), encoding="utf-8")


def cmd_align(a: argparse.Namespace) -> Report:
    from ..bgi import align, decode_digest, faces, hints, openbgi, picture_sources, profile, ui
    from ..bgi.profiles.subahibi.judgements import DEBUG_FILES, KOHD_CROSS_FILES, KOHD_FILE, KOHD_README

    jp = common.existing(a.jp, "JP copy", folder=True)
    en = common.existing(a.en, "EN copy", folder=True)
    kohd = common.existing(a.kohd, "KoHD patch folder", folder=True) if a.kohd else None
    out = common.outside_repo(a.out)
    root = Path(a.profile).expanduser().resolve() if a.profile else profile.PROFILE_DIR
    from_profile = bool(getattr(a, "profile_dispatch", False))
    if from_profile and not a.check:
        raise UsageError(
            "align: --profile-dispatch only with --check (the profile's dispatch facts are never rewritten)"
        )
    binary = None if from_profile else openbgi.find_binary(a.openbgi)
    digests = _decode_digests(a, jp, en)
    res = align.run(jp, en, binary, kohd, set(DEBUG_FILES), KOHD_CROSS_FILES, (KOHD_FILE, KOHD_README), root)
    jp_pics, en_pics = ui.picture_index(jp, res.key), ui.picture_index(en, res.key)
    ui_doc = ui.build(res, jp_pics, en_pics)
    sources, bad = _sources(a, root, (jp, en), (jp_pics, en_pics), res.key)
    tables = dict(res.tables) | {"ui.json": ui_doc, "pictures.json": picture_sources.document(sources)}
    tables[DECODE_TABLE] = decode_digest.document(digests)
    hints_doc, hint_counts = _hints(a, root, (jp, en), (jp_pics, en_pics, list(sources)), res.key)
    if hints_doc is not None:
        tables[HINTS_TABLE] = hints_doc
        bad += hints.behind(hints_doc, jp_pics, sources, res.key)
    # everything is searched before anything is written (P-REPO-1): the tables as they would be written
    unpublishable, n_hits = _publishable(tables, root, res)
    bad += unpublishable
    copy_check = None
    if a.check:
        skipped = _skipped(root, from_profile, kohd is None)
        if kohd is None:  # the tables compared without their KoHD parts, which only the patch gives
            for rel, key in KOHD_PARTS:
                tables[rel] = _with_kohd_of(tables[rel], root, rel, key)
        drift, copy_check = _drift(tables, root, res.key.check_value(), digests, skipped)
        bad += drift
        if copy_check == "same_copy" and (root / "ui.json").is_file():  # every picture key: a loaded entry
            bad += ui.check_keys(json.loads((root / "ui.json").read_text(encoding="ascii")), jp_pics, en_pics)
    else:
        foreign, own = _own(tables, root)
        bad += foreign + ui.check_keys(ui_doc, jp_pics, en_pics)
        bad += _decode_changes(root, digests, a.accept_decode_change)
        if not bad:
            _write(tables, root, own)
    _texts_out(out, res, ui_doc)
    (out / "pictures.md").write_text(picture_sources.review_markdown(sources), encoding="utf-8")
    if hint_counts is not None:  # the counts per picture category (data-check's facts; numbers only)
        with (out / "hints.json").open("w", encoding="utf-8") as f:
            common.json_dump({"detector": faces.DETECTOR, "classes": hint_counts}, f)
    classes = {c: sum(1 for x in sources if x.cls == c) for c in picture_sources.CLASSES}
    review = {r: sum(1 for x in sources if x.review == r) for r in picture_sources.REVIEW}
    lines = [f"align: FAIL {b}" for b in bad]
    m = res.aligned_msg
    agree, hidden = res.accuracy
    lines.append(
        f"align: {res.files_aligned} files in both copies; their messages {m.get('jp_units', 0)}: "
        f"1:1 {m.get('1:1', 0)}, "
        f"in n:m {m.get('jp_units_n:m', 0)}, JP-only {m.get('jp_only', 0)}, EN-only {m.get('en_only', 0)}; "
        f"accuracy check {agree}/{hidden}; "
        f"{n_hits} profile strings matching game text; pictures differing {len(sources)}: "
        + ", ".join(f"{c} {n}" for c, n in classes.items())
        + f"; for review {sum(review.values())}: "
        + ", ".join(f"{r} {n}" for r, n in review.items())
        + f" -> {out}, {root}"
    )
    lines += [f"align: decode digest of the {c} copy: {d.text()}" for c, d in digests.items()]
    if hint_counts is not None:
        per = "; ".join(f"{c} {' '.join(str(v) for v in jsonout.obj(n).values())}" for c, n in hint_counts.items())
        lines.append(f"align: hints of the shown pictures (pictures, no face, faces, with text): {per}")
    result = {
        "files_aligned": res.files_aligned,
        "messages": {k: m.get(k, 0) for k in ("jp_units", "1:1", "jp_units_n:m", "jp_only", "en_only")},
        "accuracy_check": {"paired_as_by_voice": agree, "hidden": hidden},
        "problems": bad,
        "profile_strings_in_game_text": n_hits,  # the strings themselves never leave this run's output
        "check": bool(a.check),
        "copy_check": copy_check,
        "pictures": classes,
        "pictures_for_review": review,
        "pictures_decided": picture_sources.decided_counts(sources),
        "profile_key_check": res.key.check_value(),
        "decode_digests": {c: d.as_json() for c, d in digests.items()},
        "hints": hint_counts,
        "profile": path_text(root),
        "out": path_text(out),
    }
    return Report(not bad, result, tuple(lines))


def cmd_channels(a: argparse.Namespace) -> Report:
    from ..bgi import channels

    inventory = common.existing(a.inventory, "inventory.json")
    game = common.existing(a.game, "game copy", folder=True)
    out = common.outside_repo(a.out)
    out.mkdir(parents=True, exist_ok=True)
    inv = jsonout.obj(json.loads(inventory.read_text(encoding="utf-8")))
    got = channels.measure(game, inv, out / CHANNELS)
    equal = sum(1 for m in got.values() if m.equal)
    result: common.JsonObject = {"sounds": len(got), "equal": equal, "out": path_text(out / CHANNELS)}
    lines = (f"channels: {len(got)} sounds measured, {equal} with equal channels -> {out / CHANNELS}",)
    return Report(True, result, lines)


def add_align(sub: Sub) -> None:
    s = sub.add_parser(
        "align",
        help="EN <-> JP alignment of every text unit and the UI-visible strings: content-free "
        "tables into the game profile, texts outside the repository",
    )
    s.add_argument("--jp", required=True, help="the JP copy's folder")
    s.add_argument("--en", required=True, help="the EN copy's folder")
    s.add_argument("--kohd", help="the fan translation's patch folder (its `fd29ee12a979cb69` and readme)")
    s.add_argument(
        "--jp-inventory",
        required=True,
        help="inventory.json of the JP copy (`utsusemi inventory`), whose decode digest goes to decode.json",
    )
    s.add_argument(
        "--en-inventory",
        required=True,
        help="inventory.json of the EN copy (`utsusemi inventory`), whose decode digest goes to decode.json",
    )
    s.add_argument(
        "--out",
        required=True,
        help="output folder for the texts: pairs.jsonl, alignment.md, ui.md (outside the repository)",
    )
    s.add_argument(
        "--profile", help="the game profile folder the tables go to (default: utsusemi/bgi/profiles/subahibi/)"
    )
    s.add_argument("--openbgi", help="the OpenBGI binary (default: .tools/openbgi/bin/openbgi)")
    s.add_argument(
        "--profile-dispatch",
        action="store_true",
        help="with --check: the copies' dispatch facts from the profile (dispatch.json), not scanned by the reference "
        "(a player's conversion, `utsusemi make-psp`)",
    )
    s.add_argument(
        "--placements",
        help="placements.json of `utsusemi lower --traces` (outside the repository): the pictures whose EN picture of "
        "other dimensions does not fit a placement the timeline shows, listed for review (the JP picture); without it "
        "the ones pictures.json already lists stay listed",
    )
    s.add_argument(
        "--shown",
        help="shown.json of `utsusemi lower` (outside the repository): the pictures the IR shows, whose framing hints "
        "(face boxes, text regions) go to hints.json; without it hints.json stays as recorded",
    )
    mode = s.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="write nothing into the profile; fail when its tables differ (a decode digest named with both values)",
    )
    mode.add_argument(
        "--accept-decode-change",
        action="store_true",
        help="the decoder's output changed on purpose: record it, the change shows in the diff of decode.json "
        "(without it, a decode digest that differs from the recorded one is refused)",
    )
    add_json(s)
    s.set_defaults(fn=cmd_align)


def add_channels(sub: Sub) -> None:
    s = sub.add_parser(
        "channels",
        help="whether each sound of the copy has equal channels (pass 7 stores it mono where they are, audio.md "
        "section 3) and the sample frames its decode gives (a clip's buffer holds them, ruling LR-85): the input of "
        "`lower --channels` and `convert --channels`",
    )
    s.add_argument("--inventory", required=True, help="inventory.json of the JP copy")
    s.add_argument("--game", required=True, help="the JP copy's folder (its sounds decoded)")
    s.add_argument(
        "--out",
        required=True,
        help=f"output folder (outside the repository): {CHANNELS}, reused for the archives whose SHA-256 is unchanged",
    )
    add_json(s)
    s.set_defaults(fn=cmd_channels)
