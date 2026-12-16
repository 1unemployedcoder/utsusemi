# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Commands over a copy's files: `list`, `extract`, `inventory`, `census`. Every command that writes
refuses an output folder inside the repository (common.outside_repo)."""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonValue, jsonout
from .report import Report, add_json, path_text

if TYPE_CHECKING:
    from .report import Sub


def cmd_list(a: argparse.Namespace) -> Report:
    from ..bgi.arc import Archive
    from ..bgi.layers import DSC_MAGIC, is_bse

    path = common.existing(a.archive, "archive")
    rows = []
    with Archive(path) as arc:
        lines = [f"# {arc.path.name}: {arc.kind}, {len(arc.entries)} entries"]
        for e in arc.entries:
            head = arc.head(e, 0x50)
            layer = "DSC" if head.startswith(DSC_MAGIC) else ("BSE" if is_bse(head) else "")
            rows.append({"index": e.index, "size": e.size, "layer": layer or None, "name": e.name})
            lines.append(f"{e.index:6d}  {e.size:12d}  {layer:4s}  {e.name}")
        result = {"archive": arc.path.name, "kind": arc.kind, "entries": rows}
    return Report(True, result, tuple(lines))


def cmd_extract(a: argparse.Namespace) -> Report:
    from ..bgi import bfmovie, picture, sound
    from ..bgi.arc import Archive
    from ..bgi.layers import unwrap

    path = common.existing(a.archive, "archive")
    out = common.outside_repo(a.out)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    with Archive(path) as arc:
        for e in arc.entries:
            if a.entry and e.name not in a.entry:
                continue
            stored = arc.read(e)
            safe = e.name.replace("/", "_")
            if a.raw:
                (out / safe).write_bytes(stored)
                n += 1
                continue
            data, _, _ = unwrap(stored)
            if a.convert and (data.startswith(picture.CBG_MAGIC) or picture.raw_header(data)):
                (out / f"{safe}.png").write_bytes(picture.png_bytes(picture.decode(data).rgba))
            elif a.convert and sound.is_bw(data):
                h, ogg = sound.ogg_payload(data)
                (out / f"{safe}.ogg").write_bytes(ogg)
                (out / f"{safe}.json").write_text(json.dumps(h.as_dict(), indent=1))
            elif a.convert and bfmovie.is_bfmovie(data):
                for i, fr in enumerate(bfmovie.frames(data)):
                    (out / f"{safe}_{i:03d}.png").write_bytes(picture.png_bytes(fr))
            else:
                (out / safe).write_bytes(data)
            n += 1
    return Report(True, {"entries_written": n, "out": path_text(out)}, (f"extract: {n} entries written to {out}",))


def cmd_inventory(a: argparse.Namespace) -> Report:
    from ..bgi.align import copy_key
    from ..bgi.inventory import run_inventory

    game = common.existing(a.game, "game copy", folder=True)
    jp = common.existing(a.jp, "JP copy", folder=True) if a.jp else game
    out = common.outside_repo(a.out)
    r = run_inventory(
        game,
        out,
        copy_key(jp),
        deep_audio=not a.no_deep_audio,
        full_movie=not a.no_movie_decode,
        workers=a.workers,
        skip_audio=a.skip_audio,
    )
    t = r.totals
    lines = [
        f"inventory: {t.archives} archives, {t.entries} entries, {t.decoded} decoded, "
        f"{t.failures} failures, {t.not_consumed} not consumed, "
        f"{len(r.skipped_files)} skipped files -> {out}"
    ]
    if r.not_consumed is not None:
        lines.append(f"  not consumed: every BW sound ({a.skip_audio}): {dict(r.not_consumed)}")
    lines.append(f"  decode digest: {r.decode.text()}")
    lines += [f"  FAIL {f.archive}/{f.name}: {f.error}" for f in r.failures[:20]]
    result = {
        "totals": {
            "archives": t.archives,
            "entries": t.entries,
            "decoded": t.decoded,
            "failures": t.failures,
            "not_consumed": t.not_consumed,
            "shadowed_entries": t.shadowed_entries,
            "profile_key_check": t.profile_key_check,
        },
        "skipped_files": len(r.skipped_files),
        "decode": r.decode.as_json(),
        "failures": [{"archive": f.archive, "name": f.name, "error": f.error} for f in r.failures],
        "out": path_text(out),
    }
    return Report(not t.failures, result, tuple(lines))


def cmd_census(a: argparse.Namespace) -> Report:
    from ..bgi import openbgi
    from ..bgi.census import run_census

    game = common.existing(a.game, "game copy", folder=True)
    out = common.outside_repo(a.out)
    binary = openbgi.find_binary(a.openbgi)
    r = run_census(game, out, binary, decompile=not a.no_decompile, programs=not a.no_programs)
    t = jsonout.obj(r["totals"])
    failed = len(jsonout.items(t["decompile_failed"]))
    lines = [
        f"census: {t['scenario_files']} scenario files, {t['command_calls']} command calls, "
        f"{t['distinct_commands']} distinct commands ({t['distinct_commands_ge_0x100']} >= 0x100), "
        f"{t['msg_calls']} msg calls, {failed} decompile failures, "
        f"{t['sim_text_mismatches']} argc disagreements -> {out}"
    ]
    bad = bool(failed) or jsonout.integer(t["sim_text_mismatches"]) > 0
    prog = jsonout.obj(r.get("programs") or {})
    programs: JsonValue = None
    if prog:
        rt = jsonout.obj(prog.get("roundtrip", {}))
        if rt.get("failed") or prog.get("decompile_failed"):
            bad = True
        programs = {
            "roundtrip": rt.get("programs"),
            "roundtrip_failed": rt.get("failed"),
            "decompiled": prog.get("decompiled"),
        }
        lines.append(
            f"census: system programs round trip {rt.get('programs')} / failed {rt.get('failed')}; "
            f"decompiled {prog.get('decompiled')}"
        )
    keys = ("scenario_files", "command_calls", "distinct_commands", "msg_calls", "sim_text_mismatches")
    result = {
        "totals": {k: t[k] for k in keys} | {"decompile_failed": failed},
        "programs": programs,
        "out": path_text(out),
    }
    return Report(not bad, result, tuple(lines))


def add_list(sub: Sub) -> None:
    s = sub.add_parser("list", help="list the entries of an archive")
    s.add_argument("archive", help="a .arc file")
    add_json(s)
    s.set_defaults(fn=cmd_list)


def add_extract(sub: Sub) -> None:
    s = sub.add_parser("extract", help="extract entries (layers removed; --convert: PNG / Ogg+JSON)")
    s.add_argument("archive", help="a .arc file")
    s.add_argument("--out", required=True, help="output folder (outside the repository)")
    s.add_argument("--entry", action="append", help="only this entry (repeatable)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--raw", action="store_true", help="the stored bytes, layers kept")
    g.add_argument(
        "--convert", action="store_true", help="pictures to PNG, BW to Ogg + loop JSON, BF_Movie to PNG frames"
    )
    add_json(s)
    s.set_defaults(fn=cmd_extract)


def add_inventory(sub: Sub) -> None:
    s = sub.add_parser("inventory", help="decode every entry of a game copy and write the inventory")
    s.add_argument("--game", required=True, help="the copy's folder")
    s.add_argument(
        "--jp",
        help="the JP copy, whose scenario files key the hashes of non-ASCII entry names (docs/design/profile.md "
        "section 3); default: --game, which is then the JP copy",
    )
    s.add_argument("--out", required=True, help="output folder (outside the repository)")
    s.add_argument("--no-deep-audio", action="store_true", help="skip the full Vorbis decode of every sound")
    s.add_argument("--no-movie-decode", action="store_true", help="probe movies without decoding every frame")
    s.add_argument("--workers", type=int, default=None, help="decoding processes (default: the CPU count)")
    s.add_argument(
        "--skip-audio",
        metavar="REASON",
        help="identify BW sounds without decoding them, listed as not consumed with REASON "
        "(a copy the port takes no sound from)",
    )
    add_json(s)
    s.set_defaults(fn=cmd_inventory)


def add_census(sub: Sub) -> None:
    s = sub.add_parser("census", help="scenario command census (dispatch table, decompile, histogram)")
    s.add_argument("--game", required=True, help="the copy's folder")
    s.add_argument("--out", required=True, help="output folder (outside the repository)")
    s.add_argument("--openbgi", help="the OpenBGI binary (default: .tools/openbgi/bin/openbgi)")
    s.add_argument("--no-decompile", action="store_true", help="skip decompiling the scenario files")
    s.add_argument("--no-programs", action="store_true", help="skip round-tripping and decompiling the system programs")
    add_json(s)
    s.set_defaults(fn=cmd_census)
