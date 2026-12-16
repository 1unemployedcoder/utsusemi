# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""EN <-> JP alignment of the scenario text (`utsusemi align`).

Every text a scenario command shows or keeps (the message 0x140 with its speaker, the backlog-only
line 0x143, the ruby 0x14b, the scene name 0x118 and the save comment 0x11c, the options of the
picture-button choice 0x168) is a *unit*, identified by its scenario file and the offset of its
command (and an option index). The two copies run the same dispatch table, so each file's
command structure is the anchor: per file, the other commands (pictures, sounds, voices with their
voice IDs, flags, waits; numbers left out, since the EN timing differs) form a key sequence that
is matched between the copies (difflib's longest matching blocks); between two matched anchors,
the messages of each side are aligned by a dynamic programme in the manner of Gale and Church
(lengths: the EN/JP character ratio and its variance measured on the voice-anchored pairs of the
whole game; 1:1, 1:0, 0:1, 2:1, 1:2, 2:2, 3:1, 1:3 moves; the speaker - JP names mapped to EN
names by the pairs themselves -, the voice and the line-end flag as further costs). Units bound to
a command (scene name, save comment, choice options) pair with their command's anchor.

Result per row: aligned 1:1, n:m (a merge or a split between the 2017 EN script and the 2018 HD
script), JP-only (no EN: lines added for HD, a scene cut from the EN release, the ruby the EN copy
lacks), EN-only; a confidence and its basis. Each message keeps its copy's own cursor placement (the last
0x146 / 0x147 before it), so the layout can let the translation's position win (text.md section 3). The table
(`table()`) is content-free - offsets, the hashes of the file's name and of the voice IDs (utsusemi.common.name_hash;
ruling LR-77: names are game data), the translated side's cursor placements (coordinates) and keyed text hashes on
both sides (the profile's key, derived from
the JP copy's scenario files: utsusemi.bgi.profile, docs/design/profile.md section 3) - and lives in the
game profile (bgi/profiles/subahibi/alignment/, validated by `profile.validate_alignment`; the summary
carries the key's check value); the texts themselves are written only outside the repository
(pairs.jsonl, alignment.md).

A JP-only file whose lines are lines of the KoHD scene file (the patch's scenario file `fd29ee12a979cb69`, by the hash
of its name; the JP file is a KoHD scene-replay file, ADR-0037; the profile names such files by hash) takes its English
from the fan translation of the scene file across files (`cross_file_rows`): each message is paired with the scene
file's message of the same voice ID first, then with its message of the same line hash, in the scene file's order; the
KoHD units of that message's row in the scene file's alignment are its English. A message found in the scene file
without KoHD English, and a message not found, stay JP-only: the JP original is shown (nobody writes or translates
text). Its table is alignment/kohd/<the hash of the file's name>.json, whose KoHD side is the scene file
(`kohd_sha256`).

Accuracy is measured, not assumed: the alignment is run a second time with every other voiced
line's voice hidden (its voice anchor and feature removed), and the hidden lines' pairings are
compared with the ones the voice IDs give.
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..common import ConverterError, JsonObject, JsonValue, MissingInputError, as_json_object, name_hash
from . import assets, openbgi, scenario
from . import census as census_mod
from .align_dp import Model, Row, align_file, measure_model, voice_pairs
from .align_units import Script, Unit, extract
from .profile import ProfileKey, ScenarioFile, derive_key
from .profile_schema import ALIGNMENT_FORMAT

__all__ = [
    "Model",
    "Result",
    "Row",
    "Script",
    "Unit",
    "accuracy_check",
    "align_file",
    "copy_key",
    "counts",
    "cross_file_rows",
    "extract",
    "measure_model",
    "readme_options",
    "render_markdown",
    "run",
    "table",
]

# ---- the content-free table -----------------------------------------------------------------------

TABLE_COLUMNS = ["kind", "jp", "en", "opt", "class", "conf", "basis", "voice", "jp_hash", "en_hash", "en_cursor"]


def _ints(xs: list[int]) -> list[JsonValue]:
    return list(xs)


def _strs(xs: list[str]) -> list[JsonValue]:
    return list(xs)


def _unit_hash(key: ProfileKey, u: Unit) -> str:
    assert u.text is not None, u  # the copies' text units all have literal texts; a computed one has no hash
    return key.text_hash(u.text)


def _cursors(units: list[Unit]) -> JsonValue:
    """The translation's own cursor placements of a row's units (text.md section 3, "the EN position wins"):
    null when none has one, else per unit null or [unit, x, y] (unit 0 cells, 1 pixels; null: not folded)."""
    if all(u.cursor is None for u in units):
        return None
    return [None if u.cursor is None else list[JsonValue](u.cursor) for u in units]


def table(jp: Script, en: Script, rows: list[Row], en_label: str, key: ProfileKey) -> JsonObject:
    """The alignment of one file as the game profile keeps it: offsets, the hashes of the file's name and of the voice
    IDs (utsusemi.common.name_hash, ruling LR-77), keyed text hashes, the translated side's cursor placements
    (coordinates)."""
    out_rows: list[JsonValue] = []
    for r in rows:
        uj = [jp.units[i] for i in r.jp]
        ue = [en.units[i] for i in r.en]
        u0 = (uj or ue)[0]
        row: list[JsonValue] = [
            r.kind,
            _ints([u.offset for u in uj]),
            _ints([u.offset for u in ue]),
            u0.option,
            r.cls,
            r.conf,
            r.basis,
            (name_hash(uj[0].voice) if uj and uj[0].voice else None),
            _strs([_unit_hash(key, u) for u in uj]),
            _strs([_unit_hash(key, u) for u in ue]),
            _cursors(ue),
        ]
        out_rows.append(row)
    return {
        "format": ALIGNMENT_FORMAT,
        "file": name_hash(jp.name),
        "jp_sha256": jp.sha256,
        f"{en_label}_sha256": en.sha256,
        "columns": _strs(TABLE_COLUMNS),
        "rows": out_rows,
    }


def counts(rows: list[Row]) -> dict[str, dict[str, int]]:
    """Per kind: rows by class and JP/EN units covered."""
    out: dict[str, Counter[str]] = defaultdict(Counter)
    for r in rows:
        c = out[r.kind]
        c[r.cls] += 1
        c["jp_units"] += len(r.jp)
        c["en_units"] += len(r.en)
        if r.cls == "1:1":
            c["jp_units_1:1"] += 1
        elif r.cls == "n:m":
            c["jp_units_n:m"] += len(r.jp)
            c["en_units_n:m"] += len(r.en)
            c["merges" if len(r.jp) > len(r.en) else ("splits" if len(r.jp) < len(r.en) else "n:n")] += 1
        if r.cls in ("1:1", "n:m"):
            band = "conf>=0.9" if r.conf >= 0.9 else ("conf>=0.5" if r.conf >= 0.5 else "conf<0.5")
            c[band] += 1
    return {k: dict(sorted(v.items())) for k, v in sorted(out.items())}


HIDE_RUN = 8  # the accuracy check hides the voices of runs of this many voiced lines (every other run)


def accuracy_check(jp: Script, en: Script, m: Model) -> tuple[int, int]:
    """(agreeing, hidden): the voice-anchored message pairs, in runs of HIDE_RUN, every other run
    with its voices hidden (anchors and features), so the hidden lines stand in long stretches
    without a voice as the unvoiced lines do; the alignment without them must pair each hidden JP
    message with the EN message of the same voice."""
    vp = voice_pairs(jp, en)
    hidden_pairs = [p for n, p in enumerate(vp) if (n // HIDE_RUN) % 2 == 1]
    hidden = frozenset(v for i, _ in hidden_pairs if (v := jp.units[i].voice) is not None)
    rows = align_file(jp, en, m, hidden)
    got = {r.jp[0]: r.en for r in rows if r.kind == "msg" and len(r.jp) == 1 and r.cls == "1:1"}
    agree = sum(1 for i, j in hidden_pairs if got.get(i) == (j,))
    return agree, len(hidden_pairs)


# ---- the copies -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Copy:
    """A copy's scenario files: the dispatch table, {file: (archive, Script)}, and the decoded files as the
    profile key takes them (utsusemi.bgi.profile.derive_key; only the JP copy's are used)."""

    table: dict[int, openbgi.Command]
    scripts: dict[str, tuple[str, Script]]
    files: tuple[ScenarioFile, ...]


def _dispatch_tables(
    binary: Path | None, jp: dict[int, openbgi.Command], en: dict[int, openbgi.Command]
) -> dict[str, JsonObject]:
    """The scanned tables' facts as the profile keeps them (bgi.dispatch); none when they were read from it."""
    from . import dispatch

    return {} if binary is None else {dispatch.FILE: dispatch.document({"jp": jp, "en": en})}


def load_copy(game: Path, binary: Path | None, side: str = "jp", profile_root: Path | None = None) -> Copy:
    """The scenario files of a copy (see Copy), under the dispatch table the reference scans from the copy's system
    programs (`binary`), or without the reference (None) the profile's dispatch facts of that side (bgi.dispatch)."""
    if binary is None:
        from . import dispatch
        from .profile import PROFILE_DIR

        tbl = dispatch.table(side, profile_root or PROFILE_DIR)
    else:
        _, tbl = openbgi.scan(binary, assets.system_programs(Path(game)))
    out: dict[str, tuple[str, Script]] = {}
    files = []
    for arc, name, payload in census_mod.scenario_entries(Path(game)):
        f = scenario.parse(payload)
        out[name.lower()] = (arc.name, extract(f, tbl, name, hashlib.sha256(payload).hexdigest()))
        files.append(ScenarioFile(name, payload))
    return Copy(tbl, out, tuple(files))


class NoScenarioFilesError(MissingInputError):
    """The JP copy holds no scenario file: the profile key has no input (exit 3, a missing input)."""


def _key(jp_game: Path, files: tuple[ScenarioFile, ...]) -> ProfileKey:
    if not files:
        raise NoScenarioFilesError(
            f"{jp_game}: no scenario file in its archives; the profile key is derived from the JP copy's "
            "scenario files (docs/design/profile.md section 3)"
        )
    return derive_key(files)


def copy_key(jp_game: Path) -> ProfileKey:
    """The profile key from the JP copy's scenario files (utsusemi.bgi.profile.derive_key)."""
    files = tuple(ScenarioFile(name, payload) for _, name, payload in census_mod.scenario_entries(Path(jp_game)))
    return _key(Path(jp_game), files)


def load_file(path: Path, tbl: dict[int, openbgi.Command]) -> Script:
    """A loose scenario file (the fan translation's KoHD scene file)."""
    payload = Path(path).read_bytes()
    return extract(scenario.parse(payload), tbl, Path(path).name, hashlib.sha256(payload).hexdigest())


def readme_options(text: str) -> list[str]:
    """The option strings a patch readme lists: its lines that start with '>'."""
    return [ln[1:].strip() for ln in text.splitlines() if ln.startswith(">") and ln[1:].strip()]


def table_differences(a: dict[int, openbgi.Command], b: dict[int, openbgi.Command]) -> list[str]:
    out = []
    for tok in sorted(set(a) | set(b)):
        x, y = a.get(tok), b.get(tok)
        if x is None or y is None or (x.name, x.args, x.result) != (y.name, y.args, y.result):
            out.append(f"0x{tok:03x}")
    return out


def file_class(archive: str, name: str, debug: set[str]) -> str:
    """`debug` for a developer's file (`debug`: the hashes of their names), else the hash of the file's archive."""
    return "debug" if name_hash(name) in debug else name_hash(archive)


def jp_only_rows(jp: Script) -> list[Row]:
    """A file the other copy does not have: every unit JP-only."""
    rows = [
        Row(u.kind, (i,), (), "jp_only", 1.0, "structure" if u.length else "layout") for i, u in enumerate(jp.units)
    ]
    return rows


@dataclass(frozen=True)
class CrossFile:
    """The cross-file alignment of one file to the KoHD scene file (ADR-0037): its rows (JP units of the file, KoHD
    units of the scene file) and how its messages were paired."""

    rows: list[Row]
    by_voice: int  # messages paired with the scene file's message of their voice ID
    by_hash: int  # messages paired by line hash (no scene file's message of their voice)
    voice_text_differs: int  # of those paired by voice, the ones whose line differs from the scene file's
    not_found: int  # messages with neither in the scene file: JP-only
    without_english: int  # messages found in the scene file whose row there has no KoHD units: JP-only


def _first(cands: list[int], used: set[int], cursor: int) -> int:
    """The scene file's message to pair: the first unused one at or after the cursor, else the first unused
    one, else (a line the file repeats more often than the scene file has it) the first at or after the cursor,
    else the first."""
    pool = [c for c in cands if c not in used] or cands
    return next((c for c in pool if c >= cursor), pool[0])


def cross_file_rows(src: Script, extra: Script, kohd: Script, extra_rows: list[Row], key: ProfileKey) -> CrossFile:
    """The rows of `src` against the KoHD translation of the KoHD scene file (see the module text): voice ID first,
    then line hash in the scene file's order; the English is the KoHD side of the paired message's row there
    (a row of the scene file that merges several JP messages is kept only when `src` pairs all of them, in
    order); every other unit stays JP-only."""
    msgs = [i for i, u in enumerate(extra.units) if u.kind == "msg"]
    by_voice: dict[str, list[int]] = defaultdict(list)
    by_hash: dict[str, list[int]] = defaultdict(list)
    for i in msgs:
        u = extra.units[i]
        if u.voice:
            by_voice[u.voice].append(i)
        by_hash[_unit_hash(key, u)].append(i)
    row_of = {j: r for r in extra_rows if r.kind == "msg" for j in r.jp}
    used: set[int] = set()
    cursor = 0
    pair: dict[int, tuple[int, str]] = {}  # src unit -> (extra unit, basis)
    for i, u in enumerate(src.units):
        if u.kind != "msg":
            continue
        if u.voice and u.voice in by_voice:
            j, basis = _first(by_voice[u.voice], used, cursor), "voice"
        elif _unit_hash(key, u) in by_hash:
            j, basis = _first(by_hash[_unit_hash(key, u)], used, cursor), "hash"
        else:
            continue
        pair[i] = (j, basis)
        used.add(j)
        cursor = j + 1
    rows: list[Row] = []
    differs = without = 0
    i = 0
    while i < len(src.units):
        u = src.units[i]
        if i not in pair:
            blank = u.kind == "msg" and not u.length
            rows.append(
                Row(
                    u.kind,
                    (i,),
                    (),
                    "jp_only",
                    1.0,
                    "layout" if blank else ("none" if u.kind == "msg" else "structure"),
                )
            )
            i += 1
            continue
        j, basis = pair[i]
        differs += basis == "voice" and _unit_hash(key, u) != _unit_hash(key, extra.units[j])
        r = row_of.get(j)
        run = tuple(range(i, i + len(r.jp))) if r else ()
        whole = (
            r is not None
            and r.jp[0] == j
            and all(pair.get(k, (-1, ""))[0] == x for k, x in zip(run, r.jp, strict=True))
        )
        if r is None or not r.en or not whole:
            without += 1
            rows.append(Row(u.kind, (i,), (), "jp_only", 1.0, basis))
            i += 1
            continue
        rows.append(Row(u.kind, run, r.en, "1:1" if len(run) == len(r.en) == 1 else "n:m", r.conf, basis))
        i += len(run)
    n_voice = sum(1 for _, b in pair.values() if b == "voice")
    n_msgs = sum(1 for u in src.units if u.kind == "msg")
    return CrossFile(rows, n_voice, len(pair) - n_voice, differs, n_msgs - len(pair), without)


@dataclass(frozen=True)
class PairUnit:
    """One unit of a pair as pairs.jsonl holds it (with its text: outside the repository only)."""

    off: int
    opt: int | None
    voice: str | None
    speaker: str | None
    text: str | None
    picture: str | None
    cursor: tuple[int | None, int | None, int | None] | None = None  # the copy's own placement (Unit.cursor)

    def to_json(self) -> JsonObject:
        return {
            "off": self.off,
            "opt": self.opt,
            "voice": self.voice,
            "speaker": self.speaker,
            "text": self.text,
            "picture": self.picture,
            "cursor": None if self.cursor is None else list[JsonValue](self.cursor),
        }


@dataclass(frozen=True)
class Pair:
    """A row of an alignment with the units' texts (pairs.jsonl, the review, the UI list)."""

    copy: str  # "en" or "kohd"
    file: str
    kind: str
    cls: str
    conf: float
    basis: str
    jp: tuple[PairUnit, ...]
    en: tuple[PairUnit, ...]

    def to_json(self) -> JsonObject:
        return {
            "copy": self.copy,
            "file": self.file,
            "kind": self.kind,
            "class": self.cls,
            "conf": self.conf,
            "basis": self.basis,
            "jp": [u.to_json() for u in self.jp],
            "en": [u.to_json() for u in self.en],
        }


@dataclass(frozen=True)
class Result:
    """The alignment of the copies: the profile tables, the pairs with their texts (outside the
    repository), the summary document, the figures the command line reports, the scripts."""

    tables: dict[str, JsonObject]  # profile path (relative) -> table
    pairs: tuple[Pair, ...]
    summary: JsonObject
    files_aligned: int
    aligned_msg: dict[str, int]  # messages of the files in both copies, by class
    accuracy: tuple[int, int]  # (paired as by voice, hidden)
    readme_option_hashes: tuple[str, ...]  # the KoHD readme's options (empty without KoHD)
    key: ProfileKey  # the profile's key, from the JP copy's scenario files (never written)
    jp_files: tuple[ScenarioFile, ...]  # those files (never written)
    jp: dict[str, tuple[str, Script]] = field(default_factory=dict)
    en: dict[str, tuple[str, Script]] = field(default_factory=dict)
    kohd: Script | None = None
    cross_pairs: tuple[Pair, ...] = ()  # the files aligned across files, with the KoHD English (texts)

    def texts(self) -> list[str]:
        """Every text and speaker name of the copies (for the profile's text search)."""
        out: list[str] = []
        scripts = (
            [s for _, s in self.jp.values()] + [s for _, s in self.en.values()] + ([self.kohd] if self.kohd else [])
        )
        for sc in scripts:
            for u in sc.units:
                out += [x for x in (u.text, u.speaker) if x]
                if u.kind == "ruby" and u.text:
                    out += u.text.split("\x00")
        return out


def _pair_record(label: str, file: str, jp: Script, en: Script | None, r: Row) -> Pair:
    def unit(u: Unit) -> PairUnit:
        return PairUnit(u.offset, u.option, u.voice, u.speaker, u.text, u.picture, u.cursor)

    ue = tuple(unit(en.units[i]) for i in r.en) if en else ()
    return Pair(label, file, r.kind, r.cls, r.conf, r.basis, tuple(unit(jp.units[i]) for i in r.jp), ue)


def _totals(by: dict[str, Counter[str]]) -> dict[str, dict[str, int]]:
    return {k: dict(sorted(v.items())) for k, v in sorted(by.items())}


def run(
    jp_game: Path,
    en_game: Path,
    binary: Path | None,
    kohd: Path | None = None,
    debug_files: set[str] | None = None,
    cross_files: tuple[str, ...] = (),
    kohd_files: tuple[str, str] = ("", ""),
    profile_root: Path | None = None,
) -> Result:
    """The alignment of the EN copy (and the fan translation of the KoHD scene file, and across files to it the
    `cross_files`) against the JP copy. The files are named by the hashes of their names (ruling LR-77):
    `debug_files`, `cross_files`, and `kohd_files` the scenario file the fan translation covers and its readme. With
    the reference (`binary`) the copies' dispatch tables are scanned and written into the profile (dispatch.json);
    without it (None: a player's conversion) they are the profile's."""
    jp_copy, en_copy = (load_copy(g, binary, side, profile_root) for g, side in ((jp_game, "jp"), (en_game, "en")))
    tj, jp, te, en = jp_copy.table, jp_copy.scripts, en_copy.table, en_copy.scripts
    key = _key(Path(jp_game), jp_copy.files)
    common = [k for k in sorted(jp) if k in en]
    model = measure_model([(jp[k][1], en[k][1]) for k in common])
    tables: dict[str, dict[str, Any]] = {}
    pairs: list[Pair] = []
    by_class: dict[str, Counter[str]] = defaultdict(Counter)
    by_kind: dict[str, Counter[str]] = defaultdict(Counter)
    agree = hidden = 0
    files: list[object] = []
    for k in sorted(jp):
        arc, sj = jp[k]
        cls = file_class(arc, k, debug_files or set())
        if k in en:
            se = en[k][1]
            rows = align_file(sj, se, model)
            a, h = accuracy_check(sj, se, model)
            agree, hidden = agree + a, hidden + h
            tables[f"alignment/en/{name_hash(k)}.json"] = table(sj, se, rows, "en", key)
        else:
            se = None
            rows = jp_only_rows(sj)
            tables[f"alignment/en/{name_hash(k)}.json"] = table(sj, Script("", ""), rows, "en", key) | {
                "en_sha256": None
            }
        c = counts(rows)
        files.append(
            {
                "file": name_hash(k),
                "archive": name_hash(arc),
                "class": cls,
                "in_en": se is not None,
                "counts": c,
                "dynamic_text_sites": len(sj.dynamic_text),
            }
        )
        group = "debug" if cls == "debug" else ("aligned" if se is not None else "jp_only_files")
        for kind, cc in c.items():
            if group == "aligned":
                by_class[f"{cls}/{kind}"].update(cc)
            by_kind[f"{group}/{kind}"].update(cc)
        pairs += [_pair_record("en", k, sj, se, r) for r in rows]
    summary: dict[str, object] = {
        "format": "utsusemi-alignment-summary/2",
        "profile_key_check": key.check_value(),
        "jp_scenario_files": len(jp),
        "en_scenario_files": len(en),
        "files_aligned": len(common),
        "jp_only_files": sorted(name_hash(k) for k in jp if k not in en),
        "en_only_files": sorted(name_hash(k) for k in en if k not in jp),
        "dispatch_tables_differ_at": table_differences(tj, te),
        "model": model.as_json(),
        "accuracy_check": {
            "hidden_voiced_lines": hidden,
            "paired_as_by_voice": agree,
            "share": round(agree / hidden, 5) if hidden else None,
            "hidden_in_runs_of": HIDE_RUN,
        },
        "by_kind": _totals(by_kind),
        "by_file_class": _totals(by_class),
        "audit_non_ascii_outside_text_arguments": sum((sum(s.audit.values()) for _, s in jp.values()), 0),
        "dynamic_text_sites": dict(
            sorted((name_hash(k), len(s.dynamic_text)) for k, (_, s) in jp.items() if s.dynamic_text)
        ),
        "files": files,
    }
    sk = None
    cross: list[Pair] = []
    opts: list[str] = []
    if kohd is not None:
        fk, fr = kohd_files
        name = next((k for k in jp if name_hash(k) == fk), None)
        patch = assets.named(Path(kohd), fk)
        if name is None or patch is None:
            raise MissingInputError(f"{kohd}: no scenario file of name hash {fk} in the patch or the JP copy")
        sj = jp[name][1]
        sk = load_file(patch, tj)
        rows = align_file(sj, sk, model)
        tables[f"alignment/kohd/{fk}.json"] = table(sj, sk, rows, "kohd", key)
        readme = assets.named(Path(kohd), fr)
        opts = (
            readme_options(readme.read_text(encoding="utf-8", errors="replace")) if readme and readme.is_file() else []
        )
        labels = [u.text for u in sk.units if u.kind == "choice"]
        a, h = accuracy_check(sj, sk, model)
        kohd_summary: dict[str, object] = {
            "file": fk,
            "counts": counts(rows),
            "accuracy_check": {"hidden_voiced_lines": h, "paired_as_by_voice": a},
            "readme_options": len(opts),
            "readme_options_equal_script_labels": opts == labels,
            "readme_option_hashes": [key.text_hash(o) for o in opts],
            "ruby_units_not_ascii": sum(1 for u in sk.units if u.kind == "ruby" and not (u.text or "").isascii()),
        }
        summary["kohd"] = kohd_summary
        tables[f"alignment/kohd/{fk}.json"]["readme_option_hashes"] = _strs([key.text_hash(o) for o in opts])
        pairs += [_pair_record("kohd", name, sj, sk, r) for r in rows]
        for other in sorted(f for f in jp if name_hash(f) in cross_files):
            cf = cross_file_rows(jp[other][1], sj, sk, rows, key)
            tables[f"alignment/kohd/{name_hash(other)}.json"] = table(jp[other][1], sk, cf.rows, "kohd", key)
            kohd_summary[name_hash(other)] = {
                "counts": counts(cf.rows),
                "paired_by_voice": cf.by_voice,
                "paired_by_hash": cf.by_hash,
                "paired_by_voice_line_differs": cf.voice_text_differs,
                "not_in_extra": cf.not_found,
                "in_extra_without_english": cf.without_english,
            }
            cross += [_pair_record("kohd", other, jp[other][1], sk, r) for r in cf.rows]
    doc = as_json_object(summary)
    tables["alignment/summary.json"] = doc
    tables |= _dispatch_tables(binary, tj, te)
    return Result(
        tables,
        tuple(pairs),
        doc,
        len(common),
        dict(sorted(by_kind.get("aligned/msg", Counter()).items())),
        (agree, hidden),
        tuple(key.text_hash(o) for o in opts),
        key,
        jp_copy.files,
        jp,
        en,
        sk,
        tuple(cross),
    )


# ---- renderings (outside the repository: they carry the texts) -------------------------------------


class AlignError(ConverterError):
    """A summary document without the shape the rendering reads."""


def _obj(v: JsonValue) -> JsonObject:
    if not isinstance(v, dict):
        raise AlignError(f"the alignment summary holds {type(v).__name__} where an object belongs")
    return v


def _names(v: JsonValue) -> list[str]:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def render_markdown(res: Result) -> str:
    s = res.summary
    md = [
        "# EN <-> JP alignment of the scenario text",
        "",
        "Generated by `utsusemi align` (do not edit). The content-free tables are in the game profile "
        "(converter/src/utsusemi/bgi/profiles/subahibi/alignment/); this file and pairs.jsonl carry the texts "
        "and stay outside the repository.",
        "",
        f"- Scenario files: JP {s['jp_scenario_files']}, EN {s['en_scenario_files']}, aligned {s['files_aligned']}; "
        f"JP only: {', '.join(_names(s['jp_only_files'])) or 'none'}; "
        f"EN only: {', '.join(_names(s['en_only_files'])) or 'none'}",
        f"- Dispatch tables differ at: {', '.join(_names(s['dispatch_tables_differ_at'])) or 'nothing'}",
        f"- Length model: {s['model']}",
        f"- Accuracy check: {s['accuracy_check']}",
        "",
    ]
    md += [
        "## By kind (aligned: files in both copies; jp_only_files: files the EN copy lacks; debug: the developer's)",
        "",
        "| group/kind | JP units | 1:1 | n:m rows (JP / EN units) | JP-only | EN-only | conf >= 0.9 | 0.5..0.9 "
        "| < 0.5 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for k, cv in _obj(s["by_kind"]).items():
        c = _obj(cv)
        md.append(
            f"| {k} | {c.get('jp_units', 0)} | {c.get('1:1', 0)} | {c.get('n:m', 0)} ({c.get('jp_units_n:m', 0)} / "
            f"{c.get('en_units_n:m', 0)}) | {c.get('jp_only', 0)} | {c.get('en_only', 0)} | {c.get('conf>=0.9', 0)} | "
            f"{c.get('conf>=0.5', 0)} | {c.get('conf<0.5', 0)} |"
        )
    md += [
        "",
        "## Messages by file class (aligned files)",
        "",
        "| class | JP msgs | 1:1 | in n:m | JP-only | EN-only |",
        "|---|---|---|---|---|---|",
    ]
    for k, cv in _obj(s["by_file_class"]).items():
        c = _obj(cv)
        if k.endswith("/msg"):
            md.append(
                f"| {k[:-4]} | {c.get('jp_units', 0)} | {c.get('1:1', 0)} | {c.get('jp_units_n:m', 0)} | "
                f"{c.get('jp_only', 0)} | {c.get('en_only', 0)} |"
            )
    if "kohd" in s:
        md += ["", "## KoHD (fan translation of the KoHD scene file)", "", f"- {s['kohd']}"]
    md += ["", "## Rows to review (not 1:1, or confidence < 0.5)", ""]
    jp_only_files = _names(s["jp_only_files"])
    for p in res.pairs:
        if p.cls == "1:1" and p.conf >= 0.5:
            continue
        if p.kind == "ruby" or (p.cls in ("jp_only", "en_only") and p.basis == "layout"):
            continue
        if p.cls == "jp_only" and p.basis == "structure" and not p.en and name_hash(p.file) in jp_only_files:
            continue
        md.append(f"### {p.copy} {p.file} {p.kind} {p.cls} conf {p.conf} ({p.basis})")
        for side, units in (("jp", p.jp), ("en", p.en)):
            for u in units:
                md.append(
                    f"- {side.upper()} 0x{u.off:x}"
                    + (f" opt {u.opt}" if u.opt is not None else "")
                    + (f" [{u.voice}]" if u.voice else "")
                    + (f" {u.speaker}:" if u.speaker else "")
                    + f" {(u.text or '').replace(chr(10), ' / ')}"
                )
        md.append("")
    return "\n".join(md) + "\n"
