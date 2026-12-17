# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The schemas of the game profile's tables (docs/design/profile.md section 2, INV-DATA-4): every table has
its own enumerated, typed schema with no field a text or a piece of the profile key could occupy - a string
is an enum value, the FNV-1a 64 of a game name or of a source asset key (ruling LR-77), a keyed hash of exactly
the published width or a SHA-256; a number is a bounded count or a short decimal. `validate` finds a
file's schema by its path in the profile folder and refuses a path no schema covers. The tables
(profiles/subahibi/, written by `utsusemi align` through utsusemi.bgi.profile.write, but framing.json):

- alignment/en/<the hash of a file's name>.json, alignment/kohd/<the hash>.json (`validate_alignment`) and
  alignment/summary.json (SUMMARY): the EN <-> JP alignment of every text unit and its coverage;
- ui.json (UI): the UI-visible strings and pictures the port must render;
- pictures.json (`validate_pictures`, ADR-0088): the class, source copy and review reason of every picture
  that differs between the copies;
- decode.json (DECODE, INV-CONV-5): per copy, the decode digest of utsusemi.bgi.decode_digest - a SHA-256
  over every decoded picture and frame - and the count of its items of each kind;
- hints.json (HINTS, decisions D2 and D3 of wave 4): per picture the timeline shows, by its key hash, the copy shown,
  its size, its face boxes and its text regions (utsusemi.bgi.hints);
- framing.json (FRAMING, decision D5 of wave 4): per shot, the owner's camera, written by the frame-review page
  (utsusemi.bgi.decisions), one of the two tables align does not write;
- names.json (NAMES, G-DATA-2, the owner's decisions of 2026-12-12 and 2026-12-13): the keyed hash of every game name
  the gate's search must find (HMAC-SHA-256 under the names key, which lives only on the owner's Mac;
  tools/lintkit/names.py) and the key's check value, written from the copies by tools/gamenames.py names, the other one;
- hints-steam.json and framing-steam.json (HINTS and FRAMING, ruling LR-336): the Steam mode's, the EN copy alone
  (`utsusemi.bgi.copyset`): the hints of the EN pictures its timeline shows that hints.json holds no row of, and the
  owner's cameras of framing.json carried to the EN copy's shots where they show the same pictures (`bgi.steammap`),
  written from both copies by tools/steamprofile.py.

The writer, the key of the text hashes and the searches behind the schemas (a leaked secret, a quoted game
text) are utsusemi.bgi.profile.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping

from ..common import ConverterError
from ..gen.params import CONVERTER_BGI_PARAMS_PROFILE_HASH_BITS
from .faces import DETECTOR

if CONVERTER_BGI_PARAMS_PROFILE_HASH_BITS % 8:
    raise ConverterError("spec/modules.toml converter.bgi.params.profile_hash_bits is not a whole number of bytes")
HASH_BYTES = CONVERTER_BGI_PARAMS_PROFILE_HASH_BITS // 8  # the width of every published hash
HASH = re.compile(rf"^[0-9a-f]{{{2 * HASH_BYTES}}}$")  # a published keyed hash, exactly that wide
SHA256 = re.compile(r"^[0-9a-f]{64}$")  # a SHA-256: a scenario file's (jp_sha256), a copy's decode digest


IDENT = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")  # a picture name a label may carry as it is (else x-<keyed hash>)
# a game file's, archive's, lookup group's, voice's or picture's name, a name prefix or a source asset key, as the
# tables keep it: its FNV-1a 64 (utsusemi.common.name_hash, key_hash; ruling LR-77: names are game data)
NAME = re.compile(r"^[0-9a-f]{16}$")
FILE_CLASS = re.compile(r"^(?:debug|[0-9a-f]{16})$")  # a developer's file, or the hash of its archive's name
TOKEN = re.compile(r"^0x[0-9a-f]{3,4}$")  # a scenario command's token
KINDS = ("msg", "backlog", "ruby", "scene_name", "save_comment", "choice")
CLASSES = ("1:1", "n:m", "jp_only", "en_only")
BASES = ("voice", "hash", "anchor", "length", "structure", "layout", "none")
COLUMNS = ["kind", "jp", "en", "opt", "class", "conf", "basis", "voice", "jp_hash", "en_hash", "en_cursor"]
ALIGNMENT_FORMAT = "utsusemi-alignment/3"  # /2: the translated side's cursor placements (en_cursor); /3: names hashed
CURSOR_UNITS = (0, 1)  # a cursor placement's unit: character cells, pixels (0x146, 0x147)
COUNTS = (*CLASSES, "jp_units", "en_units", "jp_units_1:1", "jp_units_n:m", "en_units_n:m", "merges", "splits")
COUNTS_ALL = (*COUNTS, "n:n", "conf>=0.9", "conf>=0.5", "conf<0.5")  # utsusemi.bgi.align.counts
COUNT_MAX = 2**32 - 1  # a count of the game's things; a wider number could carry a secret
UI_NEEDS = ("en_picture", "jp_picture", "jp_text", "render_en_text", "render_text")  # utsusemi.bgi.ui.NEEDS
UI_STATUS = ("identical", "en_own", "en_missing", "jp_missing", "en_picture_named_otherwise")
PICTURE_CATEGORIES = (  # utsusemi.bgi.inventory.classify_picture
    "background",
    "caption",
    "date_card",
    "effect",
    "event_cg",
    "rule_mask",
    "screen",
    "special_cg",
    "sprite",
    "ui",
)

Check = Callable[[object, str, list[str]], None]  # a schema node: appends `<path>: <what is wrong>`


def _is_count(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= COUNT_MAX


def count(v: object, at: str, bad: list[str]) -> None:
    if not _is_count(v):
        bad.append(f"{at}: not a count")


def boolean(v: object, at: str, bad: list[str]) -> None:
    if not isinstance(v, bool):
        bad.append(f"{at}: not a boolean")


def decimal(places: int) -> Check:
    """A number of at most `places` decimals, |v| <= 10**6 (a measured ratio, a model parameter)."""

    def check(v: object, at: str, bad: list[str]) -> None:
        x = float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else math.nan
        if not (math.isfinite(x) and abs(x) <= 10**6 and round(x, places) == x):
            bad.append(f"{at}: not a number of at most {places} decimals")

    return check


def pattern(rx: re.Pattern[str]) -> Check:
    def check(v: object, at: str, bad: list[str]) -> None:
        if not (isinstance(v, str) and rx.match(v)):
            bad.append(f"{at}: {v!r:.60} is not {rx.pattern}")

    return check


def enum(*values: object) -> Check:
    def check(v: object, at: str, bad: list[str]) -> None:
        if not any(v == x and type(v) is type(x) for x in values):
            bad.append(f"{at}: {v!r:.60} is not one of {list(values)}")

    return check


def nullable(c: Check) -> Check:
    def check(v: object, at: str, bad: list[str]) -> None:
        if v is not None:
            c(v, at, bad)

    return check


def array(item: Check) -> Check:
    def check(v: object, at: str, bad: list[str]) -> None:
        if not isinstance(v, list):
            bad.append(f"{at}: not an array")
            return
        for i, x in enumerate(v):
            item(x, f"{at}[{i}]", bad)

    return check


def mapping(name: Check, value: Check) -> Check:
    """An object whose every key passes `name` and every value `value`."""

    def check(v: object, at: str, bad: list[str]) -> None:
        if not isinstance(v, dict):
            bad.append(f"{at}: not an object")
            return
        for k, x in v.items():
            name(k, f"{at} key", bad)
            value(x, f"{at}.{k}", bad)

    return check


def obj(required: Mapping[str, Check], optional: Mapping[str, Check] | None = None, rest: Check | None = None) -> Check:
    """An object with exactly the `required` keys, any of the `optional` ones and, with `rest`, further
    keys that are the hashes of scenario files' names whose values pass `rest`."""
    opt = dict(optional or {})

    def check(v: object, at: str, bad: list[str]) -> None:
        if not isinstance(v, dict):
            bad.append(f"{at}: not an object")
            return
        bad += [f"{at}: missing {k}" for k in required if k not in v]
        for k, x in v.items():
            c = required.get(k) or opt.get(k)
            if c is None and rest is not None and isinstance(k, str) and NAME.match(k):
                c = rest
            if c is None:
                bad.append(f"{at}: unexpected {k!r:.60}")
            else:
                c(x, f"{at}.{k}", bad)

    return check


hash_, file_ = pattern(HASH), pattern(NAME)
ROW_COUNTS = mapping(enum(*COUNTS_ALL), count)
KIND_COUNTS = mapping(enum(*KINDS), ROW_COUNTS)
KINDS_RX = "|".join(KINDS)

SUMMARY = obj(
    {
        "format": enum("utsusemi-alignment-summary/2"),  # /2: names hashed (ruling LR-77)
        "profile_key_check": hash_,
        "jp_scenario_files": count,
        "en_scenario_files": count,
        "files_aligned": count,
        "jp_only_files": array(file_),
        "en_only_files": array(file_),
        "dispatch_tables_differ_at": array(pattern(TOKEN)),
        "model": obj(
            {
                "en_chars_per_jp_char": decimal(4),
                "variance": decimal(4),
                "tail_weight": decimal(4),
                "measured_on_pairs": count,
                "speakers_mapped": count,
            }
        ),
        "accuracy_check": obj(
            {
                "hidden_voiced_lines": count,
                "paired_as_by_voice": count,
                "share": nullable(decimal(5)),
                "hidden_in_runs_of": count,
            }
        ),
        "by_kind": mapping(pattern(re.compile(rf"^(?:aligned|debug|jp_only_files)/(?:{KINDS_RX})$")), ROW_COUNTS),
        "by_file_class": mapping(pattern(re.compile(rf"^(?:debug|[0-9a-f]{{16}})/(?:{KINDS_RX})$")), ROW_COUNTS),
        "audit_non_ascii_outside_text_arguments": count,
        "dynamic_text_sites": mapping(file_, count),
        "files": array(
            obj(
                {
                    "file": file_,
                    "archive": file_,
                    "class": pattern(FILE_CLASS),
                    "in_en": boolean,
                    "counts": KIND_COUNTS,
                    "dynamic_text_sites": count,
                }
            )
        ),
    },
    optional={
        "kohd": obj(
            {
                "file": file_,
                "counts": KIND_COUNTS,
                "accuracy_check": obj({"hidden_voiced_lines": count, "paired_as_by_voice": count}),
                "readme_options": count,
                "readme_options_equal_script_labels": boolean,
                "readme_option_hashes": array(hash_),
                "ruby_units_not_ascii": count,
            },
            rest=obj(  # a file aligned across files to `fd29ee12a979cb69` (ADR-0037): utsusemi.bgi.align.CrossFile
                {
                    "counts": KIND_COUNTS,
                    "paired_by_voice": count,
                    "paired_by_hash": count,
                    "paired_by_voice_line_differs": count,
                    "not_in_extra": count,
                    "in_extra_without_english": count,
                }
            ),
        )
    },
)

CHOICE = {"file": file_, "off": count, "opt": nullable(count), "jp_key": nullable(file_), "en_key": nullable(file_)}
UI = obj(
    {
        "format": enum("utsusemi-ui/2"),  # /2: names and keys hashed (ruling LR-77)
        "needs": array(enum(*UI_NEEDS)),
        "choices": array(
            obj(
                CHOICE
                | {
                    "jp_label": hash_,
                    "en_label": nullable(hash_),
                    "en_picture": enum(*UI_STATUS),
                    "needs": enum(*UI_NEEDS),
                }
            )
        ),
        "choice_totals": mapping(pattern(re.compile(rf"^(?:{'|'.join(UI_STATUS)})/(?:{'|'.join(UI_NEEDS)})$")), count),
        "kohd_choice": array(
            obj(
                CHOICE
                | {
                    "jp_label": hash_,
                    "kohd_label": nullable(hash_),
                    "readme_option": nullable(hash_),
                    "readme_equals_label": boolean,
                    "en_picture": enum(*UI_STATUS),
                    "needs": enum(*UI_NEEDS),
                }
            )
        ),
        "save_and_backlog_strings": mapping(
            enum("backlog", "save_comment", "scene_name"),
            mapping(enum("jp", "jp_blank", "en_text", "needs:render_text", "needs:none", "needs:jp_text"), count),
        ),
        "pictures_by_category": mapping(enum(*PICTURE_CATEGORIES), mapping(enum(*UI_STATUS, "en_only"), count)),
        "ui_pictures_by_prefix": mapping(file_, mapping(enum(*UI_STATUS), count)),
        "pictures_not_identical": array(
            obj(
                {
                    "jp_key": file_,
                    "en_key": nullable(file_),
                    "category": enum(*PICTURE_CATEGORIES),
                    "en": enum(*UI_STATUS),
                }
            )
        ),
        "en_only_pictures": array(file_),
    }
)


def _run(schema: Check, doc: object) -> list[str]:
    bad: list[str] = []
    schema(doc, "$", bad)
    return bad


def validate_summary(doc: object) -> list[str]:
    """Errors of alignment/summary.json against SUMMARY (empty: valid)."""
    return _run(SUMMARY, doc)


def validate_ui(doc: object) -> list[str]:
    """Errors of ui.json against UI (empty: valid)."""
    return _run(UI, doc)


def _offsets(v: object) -> bool:
    return isinstance(v, list) and all(_is_count(x) for x in v)


def _coordinate(v: object) -> bool:
    return v is None or (isinstance(v, int) and not isinstance(v, bool) and -(2**15) <= v < 2**15)


def _cursors(v: object, n: int) -> bool:
    """null, or one cursor placement per translated unit: null or [unit, x, y] (coordinates only)."""
    if v is None:
        return True
    return (
        isinstance(v, list)
        and len(v) == n
        and all(
            c is None
            or (
                isinstance(c, list)
                and len(c) == 3
                and (c[0] is None or c[0] in CURSOR_UNITS)
                and all(map(_coordinate, c))
            )
            for c in v
        )
    )


def _hashes(v: object, n: int) -> bool:
    return isinstance(v, list) and len(v) == n and all(isinstance(x, str) and HASH.match(x) for x in v)


def validate_alignment(t: object, side: str = "en") -> list[str]:
    """Errors of an alignment table against its schema (empty: valid); `side` is the copy the JP side is
    aligned with (`en`, or `kohd`: the fan translation's `fd29ee12a979cb69`, which may list its readme's options)."""
    if not isinstance(t, dict):
        return ["not an object"]
    bad = []
    other = f"{side}_sha256"
    required = {"format", "file", "jp_sha256", other, "columns", "rows"}
    optional = {"readme_option_hashes"} if side == "kohd" else set()
    if not required <= set(t) <= required | optional:
        bad.append(f"keys {sorted((set(t) ^ required) - optional)}")
    if t.get("format") != ALIGNMENT_FORMAT:
        bad.append("format")
    if not (isinstance(t.get("file"), str) and NAME.match(t["file"])):
        bad.append("file")
    if not (isinstance(t.get("jp_sha256"), str) and SHA256.match(t["jp_sha256"])):
        bad.append("jp_sha256")
    o = t.get(other)
    if not (o is None or (isinstance(o, str) and SHA256.match(o))):
        bad.append(other)
    if "readme_option_hashes" in t and not _hashes(t["readme_option_hashes"], len(t["readme_option_hashes"])):
        bad.append("readme_option_hashes")
    if t.get("columns") != COLUMNS:
        bad.append("columns")
    rows = t.get("rows")
    if not isinstance(rows, list):
        return [*bad, "rows"]
    for n, r in enumerate(rows):
        if not (isinstance(r, list) and len(r) == len(COLUMNS)):
            bad.append(f"row {n}: shape")
            continue
        kind, jp, en, opt, cls, conf, basis, voice, hj, he, cur = r
        ok = (
            kind in KINDS
            and _offsets(jp)
            and _offsets(en)
            and (jp or en)
            and (opt is None or (isinstance(opt, int) and not isinstance(opt, bool) and 0 <= opt < 256))
            and cls in CLASSES
            and isinstance(conf, (int, float))
            and not isinstance(conf, bool)
            and 0 <= conf <= 1
            and round(conf, 3) == conf
            and basis in BASES
            and (voice is None or (isinstance(voice, str) and NAME.match(voice)))
            and _hashes(hj, len(jp))
            and _hashes(he, len(en))
            and _cursors(cur, len(en))
        )
        if not ok:
            bad.append(f"row {n}: {r!r:.120}")
    return bad


# pictures.json (ADR-0088, utsusemi.bgi.picture_sources): the source a class gives when nobody needs to review
# the picture; a picture listed for review keeps the JP picture until the owner decides, with the reason
PICTURE_SOURCE = {"identical": "jp", "text": "en", "mosaic": "en", "other": "jp", "unclassified": "jp"}
PICTURE_REVIEW = (
    "cg_text",  # a text-class difference in an event or special CG (line art is not told from text)
    "mosaic_en_signal",  # the JP picture is a mosaic and the EN picture shows a mosaic signal too
    "en_mosaic",  # the EN picture shows a mosaic (a strong or a weak signal)
    "unstable",  # the class changes when a threshold moves within its range (the stability rule)
    "size_cg",  # an event or special CG whose sizes differ between the copies
    "size_disagrees",  # sizes differ and the two alignments of the overlap give different classes
    "undecided",  # the measures fall between the thresholds
    "other",  # a difference that is neither text nor mosaic
    "placement",  # the EN picture, of other dimensions, does not fit a placement the timeline shows (utsusemi lower)
    "placement_recheck",  # the EN picture, of other dimensions, is laid out by the port's own interface: the placement
    # check re-runs on it once that layout exists (Stage 3); an automatic re-check, not one for the owner's eye
)
CG_CATEGORIES = ("event_cg", "special_cg")
PICTURE_DECISIONS = {  # (class, review reason) pairs a row may hold
    ("identical", None),
    ("text", None),
    ("mosaic", None),
    ("text", "cg_text"),
    ("other", "other"),
    ("other", "en_mosaic"),
    ("unclassified", "en_mosaic"),
    ("unclassified", "mosaic_en_signal"),
    ("unclassified", "undecided"),
    ("unclassified", "unstable"),
    ("unclassified", "size_cg"),
    ("unclassified", "size_disagrees"),
    ("text", "placement"),
    ("mosaic", "placement"),
    ("text", "placement_recheck"),
    ("mosaic", "placement_recheck"),
}
PICTURE_COLUMNS = ["group", "name", "category", "class", "source", "review"]
# /3: the review reason `placement` (pass 4's placement check); /4: `placement_recheck`; /5: names hashed (ruling LR-77)
PICTURES_FORMAT = "utsusemi-pictures/5"


def picture_source(cls: str, review: str | None) -> str:
    """The copy whose picture is used: the class's own, or the JP picture while it is listed for review."""
    return "jp" if review is not None else PICTURE_SOURCE[cls]


def validate_pictures(t: object) -> list[str]:
    """Errors of pictures.json against its schema (empty: valid): every row the hashes of a lookup group and a
    picture label, a category, a class, the source that class and the review reason give, and the reason (or null)."""
    if not isinstance(t, dict):
        return ["not an object"]
    bad = []
    if set(t) != {"format", "classes", "reviews", "columns", "rows"}:
        bad.append(f"keys {sorted(t)}")
    if t.get("format") != PICTURES_FORMAT:
        bad.append("format")
    if t.get("classes") != PICTURE_SOURCE:
        bad.append("classes")
    if t.get("reviews") != list(PICTURE_REVIEW):
        bad.append("reviews")
    if t.get("columns") != PICTURE_COLUMNS:
        bad.append("columns")
    rows = t.get("rows")
    if not isinstance(rows, list):
        return [*bad, "rows"]
    bad += [f"row {n}: {r!r:.120}" for n, r in enumerate(rows) if not _picture_row(r)]
    return bad


def _picture_row(r: object) -> bool:
    if not (isinstance(r, list) and len(r) == len(PICTURE_COLUMNS) and all(isinstance(x, str) for x in r[:5])):
        return False
    group, name, category, cls, source, review = r
    return (
        (review is None or isinstance(review, str))
        and (cls, review) in PICTURE_DECISIONS
        and bool(NAME.match(group) and NAME.match(name))
        and category in PICTURE_CATEGORIES
        and source == picture_source(cls, review)
        and (review not in ("cg_text", "size_cg") or category in CG_CATEGORIES)
    )


# decode.json (INV-CONV-5, utsusemi.bgi.decode_digest): per copy, the count of the decode digest's items of each
# kind and the digest; nothing else (no per-entry hash, no name)
DECODE_FORMAT = "utsusemi-decode/1"
DECODE_KINDS = ("cbg2", "cbg1", "bf_movie_frames")  # a CompressedBG v2 or v1 picture, a BF_Movie frame
DECODE_COPIES = ("jp", "en")
DECODE = obj(
    {
        "format": enum(DECODE_FORMAT),
        "copies": obj(
            {
                c: obj({"counts": obj(dict.fromkeys(DECODE_KINDS, count)), "sha256": pattern(SHA256)})
                for c in DECODE_COPIES
            }
        ),
    }
)


def validate_decode(doc: object) -> list[str]:
    """Errors of decode.json against DECODE (empty: valid)."""
    return _run(DECODE, doc)


def fixed(*items: Check) -> Check:
    """An array of exactly these items, in order."""

    def check(v: object, at: str, bad: list[str]) -> None:
        if not isinstance(v, list) or len(v) != len(items):
            bad.append(f"{at}: not an array of {len(items)}")
            return
        for i, (c, x) in enumerate(zip(items, v, strict=True)):
            c(x, f"{at}[{i}]", bad)

    return check


# hints.json (utsusemi.bgi.hints): rows of key hash, copy shown, width, height, face boxes, text regions; a box is
# x, y, width, height in the shown picture's pixels
HINTS_FORMAT = "utsusemi-hints/1"
HINTS_COLUMNS = ["key", "source", "width", "height", "faces", "text"]
BOX = fixed(count, count, count, count)
HINTS = obj(
    {
        "format": enum(HINTS_FORMAT),
        "detector": enum(DETECTOR),
        "columns": enum(HINTS_COLUMNS),
        "rows": array(fixed(hash_, enum("jp", "en"), count, count, array(BOX), array(BOX))),
    }
)


def validate_hints(doc: object) -> list[str]:
    """Errors of hints.json against HINTS (empty: valid), its rows in key order without a repeat."""
    bad = _run(HINTS, doc)
    rows = doc.get("rows") if isinstance(doc, dict) else None
    if not bad and isinstance(rows, list):
        keys = [r[0] for r in rows]
        if keys != sorted(set(keys)):
            bad.append("rows: not in key order, or a key twice")
    return bad


# framing.json (utsusemi.bgi.decisions, decision D5 of wave 4): per shot, the owner's camera and whether he decided it
# for that shot alone (over its review group's decision, ruling W4-R5 item 5); written by the frame-review page, not by
# align. A shot's name (utsusemi.ir.framing.names): its unit's file hash, then `start`, the source offset of its
# transition's command (a later transition of that command `-<n>`), or the source offset of the last source-command op
# before it (`head` before the unit's first) and its ordinal among the shot openings after that op (`.<n>`). Its
# optional `movies` table: per movie (the FNV-1a 64 of its source key), the owner's aspect (ADR-0035, ruling LR-144:
# `crop` with its band's first source row, null for the middle; `stretch`; `fit`), checked as `ir.plan.Aspect`
FRAMING_FORMAT = "utsusemi-framing/1"
FRAMING_COLUMNS = ["shot", "mode", "y", "y2", "time", "override"]
MOVIE_COLUMNS = ["movie", "aspect", "band"]
SHOT = re.compile(r"^[0-9a-f]{16}-(?:start|[0-9a-f]{1,8}(?:-[0-9]{1,3})?|(?:[0-9a-f]{1,8}|head)\.[0-9]{1,4})$")
CAMERA_Y_MAX = 360  # a window's top on the canvas, canvas px (canvas height: never more; the build checks the screen)
CAMERA_TIME_MAX = 600_000  # a pan's tween, ms
FRAMING = obj(
    {
        "format": enum(FRAMING_FORMAT),
        "columns": enum(FRAMING_COLUMNS),
        "rows": array(
            fixed(pattern(SHOT), enum("fixed", "fit", "pan"), count, nullable(count), nullable(count), boolean)
        ),
    },
    optional={
        "movies": obj(
            {
                "columns": enum(MOVIE_COLUMNS),
                "rows": array(fixed(file_, enum("crop", "stretch", "fit"), nullable(count))),
            }
        )
    },
)


def validate_framing(doc: object) -> list[str]:
    """Errors of framing.json against FRAMING (empty: valid): rows in shot order without a repeat; a fixed or fit
    camera without a pan's end or time (a fit's top 0), a pan with both and a time (no time: a jump, not a pan);
    offsets within the canvas; movies in hash order without a repeat, each an aspect the encoder can make."""
    from ..ir.plan import Aspect

    bad = _run(FRAMING, doc)
    rows = doc.get("rows") if isinstance(doc, dict) else None
    if bad or not isinstance(rows, list):
        return bad
    movies = doc.get("movies", {"rows": []}) if isinstance(doc, dict) else {"rows": []}
    ids = [r[0] for r in movies["rows"]]
    if ids != sorted(set(ids)):
        bad.append("movies: not in hash order, or a movie twice")
    bad += [f"movie {r[0]}: {why}" for r in movies["rows"] if (why := Aspect(r[1], r[2]).problem()) is not None]
    names = [r[0] for r in rows]
    if names != sorted(set(names)):
        bad.append("rows: not in shot order, or a shot twice")
    for n, (shot, mode, y, y2, t, _) in enumerate(rows):
        pan = mode == "pan"
        if pan != (y2 is not None) or pan != (t is not None) or (mode == "fit" and y != 0) or (pan and not t):
            bad.append(f"row {n} ({shot}): a {mode} camera with {y}, {y2}, {t}")
        if max(y, y2 or 0) > CAMERA_Y_MAX or (t or 0) > CAMERA_TIME_MAX:
            bad.append(f"row {n} ({shot}): an offset or time out of range")
    return bad


# names.json (tools/gamenames.py names; the gate's search, tools/lintkit/names.py): the keyed hashes of the names it
# must find (HASH_BYTES wide), sorted and each once, the key's check value, and its bounds - the longest ASCII name and
# the longest name with a non-ASCII character
NAMES_FORMAT = "utsusemi-names/2"
NAME_LENGTH_MAX = 255  # a file name's characters (the bound of the copies' file systems)
NAMES = obj(
    {
        "format": enum(NAMES_FORMAT),
        "key_check": pattern(HASH),
        "longest": count,
        "wide_longest": count,
        "names": array(pattern(HASH)),
    }
)


def validate_names(doc: object) -> list[str]:
    """Errors of names.json against NAMES (empty: valid): its hashes sorted without a repeat, its bounds a name's."""
    bad = _run(NAMES, doc)
    if bad or not isinstance(doc, dict):
        return bad
    names = doc["names"]
    if names != sorted(set(names)):
        bad.append("names: not sorted, or a hash repeated")
    if max(doc["longest"], doc["wide_longest"]) > NAME_LENGTH_MAX:
        bad.append(f"a bound over {NAME_LENGTH_MAX} characters")
    return bad


TABLE = re.compile(r"^alignment/(en|kohd)/([0-9a-f]{16})\.json$")


# dispatch.json (utsusemi.bgi.dispatch): per copy, rows of token, module (the FNV-1a 64 of its name), the values its
# handler pops and pushes; nothing else of the reference's scan (no address, no parameter, no label)
DISPATCH_FORMAT = "utsusemi-dispatch/1"
DISPATCH_COLUMNS = ["token", "module", "args", "result"]
TOKEN_MAX = 0xFFFF  # a command token of the scenario's bytecode (a 16-bit word)
STACK_MAX = 64  # values a handler pops or pushes; a wider number could carry a secret


def _bounded(top: int) -> Check:
    def check(v: object, at: str, bad: list[str]) -> None:
        if not (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= top):
            bad.append(f"{at}: not a whole number from 0 to {top}")

    return check


DISPATCH_ROW = fixed(_bounded(TOKEN_MAX), pattern(NAME), _bounded(STACK_MAX), _bounded(STACK_MAX))
DISPATCH = obj(
    {
        "format": enum(DISPATCH_FORMAT),
        "columns": enum(DISPATCH_COLUMNS),
        "jp": array(DISPATCH_ROW),
        "en": array(DISPATCH_ROW),
    }
)


def validate_dispatch(doc: object) -> list[str]:
    """Errors of dispatch.json against DISPATCH (empty: valid): each copy's rows by token, each token once."""
    bad = _run(DISPATCH, doc)
    if bad or not isinstance(doc, dict):
        return bad
    for c in ("jp", "en"):
        tokens = [r[0] for r in doc[c]]
        if tokens != sorted(set(tokens)):
            bad.append(f"{c}: tokens not in order, or one repeated")
    return bad


# measured.json (cli.cost `_measured`, tools/shipmeasured.py): the PSP runs' GE times by site the package's cost pass
# takes, shipped so that a player's conversion takes the same remedies (lane PUBLISH): per run its name (a run's date
# and time), per site a row of SITE_FIELDS (its unit file's hash, the source offset, its bound's and the GE's p99 in ms,
# frames, misses, the GE's misses and their median time), the pairs it drew in class X and the BLUR ops it factored by
# hash, and per class of frame the model's error band; numbers and hashes only (a run's name: its date and time, a
# session window's with our label of its window, tools/window.py; G-DATA-2 searches this file like any other)
MEASURED_FORMAT = "utsusemi-measured/5"
SITE_FIELDS = ["file_hash", "src", "p99_ms", "ge_p99_ms", "frames", "missed", "ge_missed", "ge_missed_ms"]
MEASURED_COLUMNS = ["run", *SITE_FIELDS]  # a row: its run's index in `runs`, then the site's fields
RUN_NAME = re.compile(r"^[0-9]{8}-[0-9]{6}(?:-w[a-z0-9][a-z0-9.\-]{0,15})?$")  # a run, a session window's
MS = decimal(3)
MEASURED = obj(
    {
        "format": enum(MEASURED_FORMAT),
        "columns": enum(MEASURED_COLUMNS),
        "bands": mapping(enum("transition", "blur", "xfade", "masked", "plain"), fixed(decimal(4), decimal(4))),
        "runs": array(
            obj(
                {
                    "run": pattern(RUN_NAME),
                    "moved": array(fixed(file_, file_, file_)),
                    "factors": array(fixed(file_, count)),
                }
            )
        ),
        "rows": array(fixed(count, file_, count, MS, nullable(MS), count, count, count, nullable(MS))),
    }
)


def validate_measured(doc: object) -> list[str]:
    """Errors of measured.json against MEASURED (empty: valid): every row's run one of `runs`."""
    bad = _run(MEASURED, doc)
    if not bad and isinstance(doc, dict) and any(r[0] >= len(doc["runs"]) for r in doc["rows"]):
        bad.append("rows: a run index past `runs`")
    return bad


def validate(rel: str, doc: object) -> list[str]:
    """The schema of a profile file by its path (relative to the profile folder); a path no schema covers
    is refused."""
    if m := TABLE.match(rel):
        bad = validate_alignment(doc, m.group(1))
        if isinstance(doc, dict) and doc.get("file") != m.group(2):
            bad.append(f"file {doc.get('file')!r:.60} is not the table's name {m.group(2)}")
        return bad
    by_name = {
        "alignment/summary.json": validate_summary,
        "ui.json": validate_ui,
        "pictures.json": validate_pictures,
        "decode.json": validate_decode,
        "hints.json": validate_hints,
        "framing.json": validate_framing,
        "names.json": validate_names,
        # the Steam mode's (the EN copy alone, `bgi.copyset`): the EN pictures' hints and the owner's cameras carried
        # to the EN copy's shots (`bgi.steammap`, ruling LR-336), of the same schemas
        "hints-steam.json": validate_hints,
        "framing-steam.json": validate_framing,
        "dispatch.json": validate_dispatch,
        "measured.json": validate_measured,
    }
    if rel in by_name:
        return by_name[rel](doc)
    return [f"{rel}: no schema (the profile holds no other table)"]
