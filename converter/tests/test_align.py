# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The EN <-> JP alignment (utsusemi.bgi.align) on hand-built scenario files and units: argument values
and option arrays from the token stream, anchors, the dynamic programme's classes (1:1, n:m,
JP-only, EN-only), the source-line shift, the units bound to commands, the content-free table.
All texts are invented; no game data is read."""

from dataclasses import replace
from typing import Any, cast

from utsusemi.bgi import align, census, profile, profile_schema, scenario
from utsusemi.bgi.align import Script, Unit
from utsusemi.bgi.openbgi import Command
from utsusemi.common import name_hash

PUSH, LOCAL, STR, STORE, LINE = 0x00, 0x02, 0x03, 0x09, 0x7F
TABLE = {
    0x00: Command(0x00, "coremod", "push", 0, 1, 1, ()),
    0x02: Command(0x02, "coremod", "local", 0, 1, 2, ()),
    0x03: Command(0x03, "coremod", "str", 0, 1, 3, ()),
    0x09: Command(0x09, "coremod", "store", 2, 0, 4, ()),
    0x1B: Command(0x1B, "coremod", "ret", 0, 0, 5, ()),
    0x20: Command(0x20, "coremod", "add", 2, 1, 6, ()),
    0x22: Command(0x22, "coremod", "mul", 2, 1, 7, ()),
    0x3F: Command(0x3F, "coremod", "args", 0, 0, 8, ()),
    0x140: Command(0x140, "msgmod", "msg", 5, 0, 9, ()),
    0x14B: Command(0x14B, "msgmod", "msg_14b", 2, 0, 10, ()),
    0x146: Command(0x146, "msgmod", "msg_146", 2, 0, 14, ()),
    0x147: Command(0x147, "msgmod", "msg_147", 3, 0, 15, ()),
    0x168: Command(0x168, "wndmod", "slct_168", 2, 1, 11, ()),
    0x1A5: Command(0x1A5, "selmod", "snd_1a5", 1, 0, 12, ()),
    0x280: Command(0x280, "scnmod1", "bg_draw", 2, 0, 13, ()),
}


Ref = tuple[str, int]  # ("S", n): string n of the table; ("L", n): the address of local n
Value = int | str | Ref


class Builder:
    """A library-style token stream (arguments pushed right to left) with its strings."""

    def __init__(self) -> None:
        self.words: list[int | Ref] = []
        self.strings: list[str] = []
        self.line = 10

    def s(self, text: str) -> Ref:
        self.strings.append(text)
        return ("S", len(self.strings) - 1)

    def stmt(self) -> None:
        self.words += [LINE, self.s("t.bss"), self.line]
        self.line += 3

    def push(self, v: Value) -> None:
        if isinstance(v, tuple):  # ("L", n): the address of local n
            self.words += [LOCAL, v[1]]
        else:
            self.words += [STR, self.s(v)] if isinstance(v, str) else [PUSH, v & 0xFFFFFFFF]

    def call(self, tok: int, *args: Value) -> None:
        self.stmt()
        for v in reversed(args):
            self.push(v)
        self.words.append(tok)

    def store_option(self, local: int, i: int, field: int, value: Value) -> None:
        self.stmt()
        self.words += [LOCAL, local, PUSH, i, PUSH, 16, 0x22, 0x20, PUSH, field, 0x20]
        self.push(value)
        self.words += [STORE, 2]

    def build(self) -> bytes:
        blob = bytearray()
        offs: list[int] = []
        for t in self.strings:
            offs.append(len(blob))
            blob += t.encode("cp932") + b"\0"
        refs = [*self.words, 0x1B]
        code_len = 4 * len(refs)  # a string reference is one operand word
        words = [code_len + offs[w[1]] if isinstance(w, tuple) else w for w in refs]
        return scenario.build([], [("main", 0)], words, bytes(blob))


# the profile key of a synthetic JP copy of one empty scenario file (docs/design/profile.md section 3)
KEY = profile.derive_key([profile.ScenarioFile("t", scenario.build([], [("main", 0)], [0x1B], b""))])


def test_simulation_keeps_argument_values_and_stores() -> None:
    b = Builder()
    b.call(0x140, "a line", "Speaker", 0, 1, 1)
    b.store_option(0x20, 1, 12, "label two")
    b.call(0x280, "bg0001", -320)
    f = scenario.parse(b.build())
    r = census.simulate(f, TABLE, "x")
    msg, bg = r.sites
    assert [(v.kind, v.value) for v in msg.args] == [
        ("str", "a line"),
        ("str", "Speaker"),
        ("int", 0),
        ("int", 1),
        ("int", 1),
    ]
    assert [(v.kind, v.value) for v in bg.args] == [("str", "bg0001"), ("int", -320)]
    assert [(s[1], s[2].value) for s in r.stores] == [((0x20, 28), "label two")]


def test_args_n_reverses_the_values() -> None:
    f = scenario.parse(scenario.build([], [("main", 0)], [PUSH, 1, PUSH, 2, 0x3F, 2, 0x280, 0x1B], b""))
    (site,) = census.simulate(f, TABLE, "x").sites
    assert [v.value for v in site.args] == [1, 2] and site.explicit


def _choice_file(labels: list[str], speaker_text: str) -> Builder:
    b = Builder()
    b.call(0x1A5, "vq_000001")
    b.call(0x140, speaker_text, "Speaker", 0, 1, 1)
    b.call(0x14B, "base", "reading")
    b.call(0x140, "another line", 0, 0, 1, 1)
    for i, lab in enumerate(labels):
        b.store_option(0x20, i, 0, f"pick_{i}")
        b.store_option(0x20, i, 4, 160)
        b.store_option(0x20, i, 8, 320 + 160 * i)
        b.store_option(0x20, i, 12, lab)
    b.call(0x168, len(labels), ("L", 0x20))
    return b


def test_extract_units_anchors_and_choice_options() -> None:
    b = _choice_file(["first label", "second label"], "spoken")
    f = scenario.parse(b.build())
    sc = align.extract(f, TABLE, "t", "0" * 64)
    kinds = [(u.kind, u.text, u.voice, u.option, u.picture) for u in sc.units]
    assert kinds == [
        ("msg", "spoken", "vq_000001", None, None),
        ("ruby", "base\x00reading", None, None, None),
        ("msg", "another line", None, None, None),
        ("choice", "first label", None, 0, "pick_0"),
        ("choice", "second label", None, 1, "pick_1"),
    ]
    assert sc.units[1].ruby_of == 2
    assert sc.anchors[0] == ("voice", "vq_000001") and sc.anchors[-1] == (0x168, 2, ("pick_0", "pick_1"))
    assert all(u.line > 0 for u in sc.units) and not sc.dynamic_text and not sc.audit


def test_extract_keeps_each_messages_own_cursor_placement() -> None:
    """The copy's own cursor placements (text.md section 3, "the EN position wins"): the last 0x146 / 0x147 before
    a message is its cursor (cells or pixels); the next message has none of its own; the commands stay anchors."""
    b = Builder()
    b.call(0x146, 4, 2)
    b.call(0x140, "placed in cells", 0, 0, 1, 1)
    b.call(0x140, "flowing", 0, 0, 1, 1)
    b.call(0x147, 0, 9, 9)
    b.call(0x147, 1, 120, 30)
    b.call(0x140, "placed in pixels", 0, 0, 1, 1)
    sc = align.extract(scenario.parse(b.build()), TABLE, "t", "0" * 64)
    assert [u.cursor for u in sc.units] == [(0, 4, 2), None, (1, 120, 30)]
    assert [k[0] for k in sc.anchors] == [0x146, 0x147, 0x147]
    t = align.table(sc, sc, align.align_file(sc, sc, M), "en", KEY)
    assert profile_schema.validate_alignment(t) == []
    assert [r[-1] for r in cast(list[Any], t["rows"])] == [[[0, 4, 2]], None, [[1, 120, 30]]]


# ---- the alignment on units built directly ---------------------------------------------------------------


def unit(
    text: str | None,
    voice: str | None = None,
    speaker: str | None = None,
    line: int = -1,
    flags: tuple[int, ...] = (0, 1, 1),
    kind: str = "msg",
) -> Unit:
    return Unit(kind, 0, text=text, voice=voice, speaker=speaker, flags=flags, line=line)


def script(items: list[Unit | tuple[Any, ...]], anchor_lines: tuple[int, ...] = ()) -> Script:
    """items: units and anchor keys (tuples) in order; offsets and segment positions filled in."""
    units: list[Unit] = []
    anchors: list[tuple[Any, ...]] = []
    offsets: list[int] = []
    voices: list[tuple[int, str]] = []
    off = 0
    for it in items:
        off += 16
        if isinstance(it, tuple):
            anchors.append(it)
            offsets.append(off)
            if it[0] == "voice":
                voices.append((len(anchors) - 1, it[1]))
        else:
            units.append(replace(it, offset=off, after=len(anchors) - 1))
    lines = anchor_lines or tuple(-1 for _ in anchors)
    return Script("t", "0" * 64, tuple(units), tuple(anchors), tuple(offsets), lines, tuple(voices))


M = align.Model(c=2.0, s2=6.0, tail=0.02)


def rows_of(jp: Script, en: Script, m: align.Model = M) -> list[tuple[str, list[str | None], list[str | None]]]:
    return [
        (r.cls, [jp.units[i].text for i in r.jp], [en.units[i].text for i in r.en])
        for r in align.align_file(jp, en, m)
        if r.kind == "msg"
    ]


def test_identical_structure_is_one_to_one() -> None:
    jp = script([("voice", "v1"), unit("aaaa", "v1"), (0x280, "bg1"), unit("bbbbbb"), unit("cc")])
    en = script([("voice", "v1"), unit("AAAAAAAA", "v1"), (0x280, "bg1"), unit("BBBBBBBBBBBB"), unit("CCCC")])
    assert rows_of(jp, en) == [
        ("1:1", ["aaaa"], ["AAAAAAAA"]),
        ("1:1", ["bbbbbb"], ["BBBBBBBBBBBB"]),
        ("1:1", ["cc"], ["CCCC"]),
    ]


def test_merge_split_and_one_sided_lines() -> None:
    a = "x" * 20
    jp = script(
        [
            (0x280, "bg1"),
            unit(a),
            unit(a),
            (0x280, "bg2"),
            unit("y" * 30),
            (0x280, "bg3"),
            unit("z" * 10),
            unit("w" * 25),
            (0x280, "bg4"),
        ]
    )
    en = script(
        [
            (0x280, "bg1"),
            unit("X" * 80),
            (0x280, "bg2"),
            unit("Y" * 30),
            unit("Y" * 30),
            (0x280, "bg3"),
            unit("W" * 50),
            (0x280, "bg4"),
            unit("E" * 40),
        ]
    )
    got = rows_of(jp, en)
    assert got[0] == ("n:m", [a, a], ["X" * 80])  # merged in EN
    assert got[1] == ("n:m", ["y" * 30], ["Y" * 30, "Y" * 30])  # split in EN
    assert ("jp_only", ["z" * 10], []) in got and ("1:1", ["w" * 25], ["W" * 50]) in got
    assert got[-1] == ("en_only", [], ["E" * 40])  # after the last anchor, only EN has a line


def test_source_line_shift_pairs_runs_of_alike_lines() -> None:
    # five JP lines of one length; the EN side has an extra line in front whose length fits a JP line
    # better than the true counterpart of the last one does, so lengths alone shift every pair by
    # one; the source-line shift of the anchors around (+1) pairs them as compiled.
    jp = script([(0x280, "bg1"), *[unit("j" * 20, line=100 + 3 * k) for k in range(5)], (0x280, "bg2")], (90, 120))
    en_lens = [44, 44, 44, 44, 36]
    en = script(
        [
            (0x280, "bg1"),
            unit("E" * 40, line=98),
            *[unit("e" * n, line=101 + 3 * k) for k, n in enumerate(en_lens)],
            (0x280, "bg2"),
        ],
        (91, 121),
    )
    rows = align.align_file(jp, en, M)
    pairs = [(jp.units[r.jp[0]].line, en.units[r.en[0]].line) for r in rows if r.cls == "1:1"]
    assert pairs == [(100 + 3 * k, 101 + 3 * k) for k in range(5)]
    assert [en.units[r.en[0]].line for r in rows if r.cls == "en_only"] == [98]


def test_two_speakers_never_merge() -> None:
    jp = script([(0x280, "bg1"), unit("a" * 10, speaker="P"), unit("b" * 10, speaker="Q"), (0x280, "bg2")])
    en = script([(0x280, "bg1"), unit("A" * 40, speaker="p"), (0x280, "bg2")])
    assert [c for c, _, _ in rows_of(jp, en)] != ["n:m"]


def _option(text: str, k: int) -> Unit:
    return replace(unit(text, kind="choice"), anchor=0, option=k, picture=f"p{k}")


def test_bound_units_ruby_and_the_table() -> None:
    jp = script(
        [
            (0x168, 2, ("p0", "p1")),
            _option("jp label 0", 0),
            _option("jp label 1", 1),
            replace(unit("r\x00rr", kind="ruby"), ruby_of=3),
            unit("line"),
        ]
    )
    en = script([(0x168, 2, ("p0", "p1")), _option("en label 0", 0), _option("en label 1", 1), unit("LINE....")])
    rows = align.align_file(jp, en, M)
    by = {(r.kind, r.cls) for r in rows}
    assert ("choice", "1:1") in by and ("ruby", "jp_only") in by and ("msg", "1:1") in by
    t = align.table(jp, en, rows, "en", KEY)
    assert profile_schema.validate_alignment(t) == []
    row: Any = cast(list[Any], t["rows"])[0]
    assert row[0] == "choice" and row[3] == 0 and row[8] == [KEY.text_hash("jp label 0")]


def test_model_and_accuracy_check_on_voices() -> None:
    jp: list[Unit | tuple[Any, ...]] = []
    en: list[Unit | tuple[Any, ...]] = []
    for k in range(40):
        jp += [("voice", f"v{k}"), unit("j" * (5 + k % 7), f"v{k}", speaker="P")]
        en += [("voice", f"v{k}"), unit("e" * (2 * (5 + k % 7) + 1), f"v{k}", speaker="p")]
    j, e = script(jp), script(en)
    m = align.measure_model([(j, e)])
    assert m.pairs == 40 and 2.0 < m.c < 2.3 and m.speakers == {"P": "p"}
    agree, hidden = align.accuracy_check(j, e, m)
    assert hidden == 16 and agree == hidden


def test_readme_options() -> None:
    assert align.readme_options("text\n>First one\n> Second\n>\nmore") == ["First one", "Second"]


def test_cross_file_alignment_of_a_replay_file_to_extra() -> None:
    """INV-DATA-8 on an 9_zz-like file: its lines are lines of a synthetic KoHD scene file (one voiced line whose
    text occurs twice in the scene file goes to the line of its voice; a repeated unvoiced line follows the scene
    file's order; one line of the scene file has no KoHD English; one line is not in it): voice ID first, then line
    hash in the scene file's order, the English from the KoHD side of the scene file's row; the rest JP-only.
    The real counts are asserted by data-check (facts.json kohd.*, cited in the design)."""
    extra = script(
        [
            unit("same words", "v1"),
            unit("plain one"),
            unit("same words", "v2"),
            unit("again"),
            unit("left untranslated"),
            unit("again"),
        ]
    )
    kohd = script([unit("SAME 1", "v1"), unit("PLAIN"), unit("SAME 2", "v2"), unit("AGAIN 1"), unit("AGAIN 2")])
    extra_rows = [
        align.Row("msg", (0,), (0,), "1:1", 1.0, "voice"),
        align.Row("msg", (1,), (1,), "1:1", 0.95, "anchor"),
        align.Row("msg", (2,), (2,), "1:1", 1.0, "voice"),
        align.Row("msg", (3,), (3,), "1:1", 1.0, "anchor"),
        align.Row("msg", (4,), (), "jp_only", 0.9, "structure"),
        align.Row("msg", (5,), (4,), "1:1", 1.0, "anchor"),
    ]
    replay = script(
        [
            unit("same words", "v2"),
            unit("again"),
            unit("again"),
            unit("plain one"),
            unit("left untranslated"),
            unit("only in the replay"),
        ]
    )
    cf = align.cross_file_rows(replay, extra, kohd, extra_rows, KEY)
    got = [(r.cls, r.basis, [kohd.units[k].text for k in r.en]) for r in cf.rows]
    assert got == [
        ("1:1", "voice", ["SAME 2"]),  # the voice decides between the two equal lines
        ("1:1", "hash", ["AGAIN 1"]),  # repeated lines in the scene file's order
        ("1:1", "hash", ["AGAIN 2"]),
        ("1:1", "hash", ["PLAIN"]),
        ("jp_only", "hash", []),  # found in the scene file, no KoHD English: the JP original is shown
        ("jp_only", "none", []),  # not in the scene file: the JP original is shown
    ]
    assert cf.rows[3].conf == 0.95  # the confidence of the scene file's row
    assert (cf.by_voice, cf.by_hash, cf.not_found, cf.without_english, cf.voice_text_differs) == (1, 4, 1, 1, 0)
    t = align.table(replay, kohd, cf.rows, "kohd", KEY)
    assert profile_schema.validate_alignment(t, "kohd") == []
    first: Any = cast(list[Any], t["rows"])[0]
    assert first[9] == [KEY.text_hash("SAME 2")] and first[7] == name_hash("v2")  # the voice ID's hash (LR-77)
