# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 1 (utsusemi.bgi.lower and its parts program, specialize, slots, motion, resolve) on synthetic token
streams: the stack simulation, constant folding and unrolling, locals kept in work words, one test per coverage
decision kind, site keys that no unrelated change moves, the operand keys (INV-DATA-7), INV-DATA-6, INV-SCR-5,
INV-SCR-6, INV-SCR-11, the projection and the D3 motion decision, the object replay."""

from __future__ import annotations

import math

import pytest

from utsusemi.bgi import curves, lower, lower_emit, motion, program, scenario, slots, specialize
from utsusemi.bgi.profiles.subahibi import judgements, procedures
from utsusemi.bgi.resolve import Entry, ResolveError, Resolver, derived
from utsusemi.common import name_hash
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir

# a synthetic dispatch table: (pops, pushes) per token, as the game's table states them for these commands
TABLE = {
    t: program.Signature(a, r)
    for t, a, r in (
        (0x140, 5, 0),
        (0x141, 0, 1),
        (0x15E, 1, 0),
        (0x2E0, 3, 0),
        (0x139, 7, 0),
        (0x1A5, 1, 0),
        (0x184, 1, 0),
        (0x185, 3, 0),
        (0x110, 1, 0),
        (0x111, 0, 0),
        (0x151, 0, 0),
        (0x380, 8, 0),
        (0x280, 2, 0),
        (0x2C0, 16, 0),
        (0x2C2, 8, 0),
        (0x2C6, 4, 0),
        (0x2C8, 8, 0),
        (0x2DC, 1, 0),
        (0x168, 2, 1),
        (0x16C, 1, 0),
        (0x169, 0, 1),
        (0x0E7, 1, 1),
        (0x0E1, 1, 1),
        (0x0E0, 2, 0),
        (0x0F0, 1, 0),
        (0x0F4, 0, 0),
        (0x12C, 0, 1),
        (0x0A0, 1, 1),
        (0x7F, 0, 0),
        (0x2CA, 4, 0),
        (0x2F8, 2, 0),
        (0x300, 16, 0),
        (0x302, 19, 0),
        (0x306, 3, 0),
        (0x308, 10, 0),
        (0x289, 4, 0),
        (0x288, 1, 0),
        (0x281, 5, 0),
        (0x241, 5, 0),
        (0x236, 7, 0),
        (0x23C, 5, 0),
        (0x3F1, 2, 0),
        (0x158, 1, 0),
        (0x230, 6, 0),
        (0x232, 6, 0),
        (0x233, 2, 0),
        (0x237, 3, 0),
        (0x238, 7, 0),
        (0x23D, 5, 0),
        (0x3F0, 5, 0),
        (0x248, 11, 0),
        (0x24C, 10, 0),
        (0x30E, 4, 0),
        (0x3C0, 1, 0),
        (0x3C1, 1, 0),
        (0x3C7, 2, 0),
        (0x3D0, 3, 0),
        (0x3D2, 4, 0),
        (0x3D4, 1, 0),
        (0x3D6, 1, 0),
        (0x3D8, 1, 0),
        (0x388, 2, 0),
        (0x348, 2, 0),
        (0x351, 4, 0),
        (0x284, 3, 0),
    )
}
PUSH, STR, LOCAL, ADDR, LOAD, STORE, STORE2, LINE = 0x00, 0x03, 0x02, 0x01, 0x08, 0x09, 0x0A, 0x7F
ADD, SUB, MUL, EQ, LT, JMP, JCC = 0x20, 0x21, 0x22, 0x30, 0x34, 0x18, 0x19


class Asm:
    """A library-style scenario function (format documentation: frame prologue, `addr H; try`, the body with
    `line` before every statement, `endtry`, the epilogue), assembled with its string table and labels."""

    def __init__(self, frame: int = 4) -> None:
        self.frame = frame
        self.body: list[tuple[int, object]] = []
        self.strings: list[str] = ["syn.src"]  # `line` names the source file (a string operand) and the line

    def t(self, tok: int, operand: object = None) -> Asm:
        self.body.append((tok, operand))
        return self

    def line(self) -> Asm:
        return self.t(LINE, (0, 0))

    def push(self, v: int) -> Asm:
        return self.t(PUSH, v & 0xFFFFFFFF)

    def s(self, text: str) -> Asm:
        self.strings.append(text)
        return self.t(STR, ("str", len(self.strings) - 1))

    def label(self, name: str) -> Asm:
        return self.t(-1, name)

    def call(self, tok: int, *args: int | str) -> Asm:
        """A statement calling `tok`, its arguments pushed right to left (the first on top)."""
        self.line()
        for a in reversed(args):
            self.s(a) if isinstance(a, str) else self.push(a)
        return self.t(tok)

    def build(self) -> bytes:
        words_pre = [
            (0x10, None),
            (PUSH, self.frame),
            (ADD, None),
            (0x11, None),
            (ADDR, ("label", "_end")),
            (0x1E, None),
        ]
        words_post = [(0x1F, None), (0x10, None), (PUSH, self.frame), (SUB, None), (0x11, None), (0x1B, None)]
        seq = words_pre + self.body + [(-1, "_end")] + words_post
        size = {LINE: 3, PUSH: 2, STR: 2, LOCAL: 2, ADDR: 2, LOAD: 2, STORE: 2, STORE2: 2, JCC: 2}
        pos, labels = 0, {}
        for tok, op in seq:
            if tok == -1:
                labels[op] = pos
            else:
                pos += 4 * size.get(tok, 1)
        code_len = pos
        table = b""
        offs = []
        for text in self.strings:
            offs.append(code_len + len(table))
            table += text.encode("cp932") + b"\0"
        words: list[int] = []
        for tok, op in seq:
            if tok == -1:
                continue
            words.append(tok)
            if tok == LINE:
                words += [offs[0], 0]
            elif isinstance(op, tuple) and op[0] == "str":
                words.append(offs[op[1]])
            elif isinstance(op, tuple) and op[0] == "label":
                words.append(labels[op[1]])
            elif tok in size:
                assert isinstance(op, int)
                words.append(op)
        return scenario.build([], [("main", 0)], words, table)


def parse(asm: Asm) -> program.Program:
    return program.build(scenario.parse(asm.build()), TABLE)


def spec(asm: Asm) -> list[specialize.Item]:
    return specialize.specialize(parse(asm), tuple(range(200, 256)))


SOURCES = (
    Entry(
        "data02000.arc",
        "bg01",
        ("data02xxx.arc",),
        "background",
        "",
        "src:data02000.arc/bg01:00000000000000a1",
        1280,
        960,
    ),
    Entry(
        "data02010.arc", "bs01", ("data02xxx.arc",), "sprite", "", "src:data02010.arc/bs01:00000000000000b1", 400, 900
    ),
    Entry(
        "data02010.arc", "bs02", ("data02xxx.arc",), "sprite", "", "src:data02010.arc/bs02:00000000000000b2", 400, 900
    ),
    Entry(
        "data02020.arc", "fb01", ("data02xxx.arc",), "sprite", "", "src:data02020.arc/fb01:00000000000000d1", 800, 300
    ),
    Entry(
        "data02020.arc", "fb03", ("data02xxx.arc",), "sprite", "", "src:data02020.arc/fb03:00000000000000d3", 800, 300
    ),
    Entry(
        "data02030.arc", "mk01", ("data02xxx.arc",), "mask", "", "src:data02030.arc/mk01:00000000000000e1", 1280, 960
    ),
    Entry("data04014.arc", "aa_0001", ("data04xxx.arc",), "voice", "aa", "src:data04014.arc/aa_0001:00000000000000c1"),
    Entry("data04021.arc", "bb_0001", ("data04xxx.arc",), "voice", "bb", "src:data04021.arc/bb_0001:00000000000000c2"),
)
# the lights' picture: the system pictures' one picture of the profile's size with alpha (ruling LR-40)
LIGHT = Entry("pictures.arc", "lt", ("pictures.arc",), "ui", "", "src:pictures.arc/lt:00000000000000f1", 45, 43, bpp=32)
ENTRIES = (*SOURCES, LIGHT)
# the copy's speakers (ruling LR-286 (c)): a voice's speaker is the first list holding a prefix of its name (by the
# prefix's length and name hash, case alike); a name in none is no speaker's
SPEAKERS = (((2, name_hash("zz")), (2, name_hash("aa"))), ((3, name_hash("BB_")),))
RES = Resolver.build(ENTRIES, SPEAKERS)


def lower_one(asm: Asm, name: str = "syn", res: Resolver = RES) -> lower.Lowered:
    items = specialize.specialize(parse(asm), tuple(range(200, 256)))
    met = slots.replay({name: items}, [name])
    return lower.lower_unit(name, "0123456789abcdef", items, res, met)


def names(u: ir.Unit) -> list[str]:
    return [o.name for o in u.ops()]


# ---- the stack simulation ---------------------------------------------------------------------------------------


def test_stack_simulation_arguments_folding_and_leftovers() -> None:
    """Arguments in call order (the first was pushed last), `x * -1` and array addresses folded, data left at
    the end of a statement counted to its last command, leftover data with no command listed as an anomaly."""
    a = Asm(frame=36)
    a.call(0x140, "line", 0, 0, 1, 1)
    a.line().push(40).push(-1).t(MUL).push(7).t(0x110)  # 0x110 pops 1: the value left belongs to it
    a.line().t(LOCAL, 32).push(1).push(16).t(MUL).t(ADD).push(12).t(ADD).s("opt").t(STORE, 2)
    a.line().t(LOCAL, 32).push(4).t(ADD)  # an address computed and dropped: leftover data, no command
    p = parse(a)
    msg, filt, store = p.statements[0], p.statements[1], p.statements[2]
    assert isinstance(msg, program.Call) and msg.args == (
        program.Text("line"),
        program.Const(0),
        program.Const(0),
        program.Const(1),
        program.Const(1),
    )
    assert isinstance(filt, program.Call) and filt.args == (program.Const(7), program.Const(-40))
    assert isinstance(store, program.Store) and store.addr == program.LocalAddr(32, 28)
    assert p.anomalies and p.anomalies[0][0] == "leftover_data_unattributed"
    assert p.frame == 36


def test_stack_simulation_refuses_what_the_game_never_does() -> None:
    a = Asm()
    a.line().t(LOCAL, 4).t(LOAD, 0).push(0).t(EQ).t(ADDR, ("label", "_end")).t(JCC, 0)
    with pytest.raises(program.ProgramError, match="dword"):
        parse(a)


# ---- specialisation -----------------------------------------------------------------------------------------------


def _loop(a: Asm) -> Asm:
    """`L = 0; do { wait(100 + L); L = L + 1 } while (L < 3)` (the loop's local feeds a constant operand)."""
    a.line().t(LOCAL, 4).push(0).t(STORE, 2)
    a.label("top").line().t(LOCAL, 4).t(LOAD, 2).push(100).t(ADD).t(0x110)
    a.line().t(LOCAL, 4).t(LOCAL, 4).t(LOAD, 2).push(1).t(ADD).t(STORE, 2)
    a.line().t(LOCAL, 4).t(LOAD, 2).push(3).t(LT).t(ADDR, ("label", "out")).t(JCC, 0)
    a.line().t(ADDR, ("label", "top")).t(JMP).label("out")
    return a


def test_constant_loop_unrolls() -> None:
    items = spec(_loop(Asm()))
    waits = [it.args for it in items if isinstance(it, specialize.SCall)]
    assert waits == [(100,), (101,), (102,)]
    assert not [it for it in items if isinstance(it, ir.Op) and it.name == "JUMP_IF"]


def test_branch_on_a_flag_and_locals_the_run_keeps() -> None:
    """A branch on a flag becomes JUMP_IF (the jump when the comparison fails, `jcc 0`); a local that only steers
    branches lives in a spare work word, zeroed when the unit starts (a frame starts zeroed); a negative
    constant stored there is built by CALC (immediates are unsigned, ruling N3)."""
    a = Asm()
    a.line().push(5).t(0x0E7).push(0).t(EQ).t(ADDR, ("label", "skip")).t(JCC, 0)
    a.call(0x111)
    a.label("skip").line().t(LOCAL, 4).push(-1).t(STORE, 2)
    a.line().t(LOCAL, 4).t(LOAD, 2).push(2).t(EQ).t(ADDR, ("label", "end2")).t(JCC, 0)
    a.call(0x111).label("end2")
    items = spec(a)
    ops = [it for it in items if isinstance(it, ir.Op)]
    jif = [o for o in ops if o.name == "JUMP_IF"]
    assert jif[0]["a"] == ir.Val(g.ValKind.GFLAG, 5) and jif[0]["cmp"] == g.Cmp.NE
    var = ir.Val(g.ValKind.LWORK, 255)
    assert ops[0].name == "SET" and ops[0]["dst"] == var and ops[0]["src"] == ir.imm(0)
    calc = [o for o in ops if o.name == "CALC"]
    assert calc and calc[0]["op"] == g.Calc.SUB and calc[0]["b"] == ir.imm(1)
    assert jif[1]["a"] == var


def test_merge_ignores_dead_array_cells() -> None:
    """Two paths that filled an array differently merge where the array is no longer read (cell liveness)."""
    a = Asm(frame=20)
    a.line().push(1).t(0x0E7).push(0).t(EQ).t(ADDR, ("label", "else")).t(JCC, 0)
    a.line().t(LOCAL, 16).s("a").t(STORE, 2)
    a.line().t(ADDR, ("label", "join")).t(JMP)
    a.label("else").line().t(LOCAL, 16).s("b").t(STORE, 2)
    a.label("join").call(0x111).call(0x111)
    items = spec(a)
    assert sum(1 for it in items if isinstance(it, specialize.SCall)) == 2


# ---- one test per coverage decision kind ----------------------------------------------------------------------------


def test_decision_kinds_op_folded_data_refused() -> None:
    a = Asm()
    a.call(0x1A5, "aa_0001").call(0x140, "line", "who", 0, 1, 1)  # op (voice attached to the MSG)
    a.line().t(0x141)  # folded: a page break for the layout pass (its result is discarded)
    a.call(0x139, 0, 0, 0, 0, 0, 0, 0)  # data: the gallery definition (package data)
    a.call(0x15E, 0)  # op: the PC window's button bar, only its time kept (W3-R17)
    lw = lower_one(a)
    assert names(lw.unit) == ["VOICE_PLAY", "WINDOW_SHOW", "MSG", "WINDOW_BAR", "RET"]  # the procedure shows the window
    show, msg, bar = list(lw.unit.ops())[1:4]
    assert (show["fade"], show["lead"], show["tail"]) == (148, 0, 2)  # W3-R16: its own frames (W3-R22: whole ticks)
    assert (show["unfade"], show["unfade_lead"], show["unfade_tail"]) == (150, 5, 5)  # W3-R23: a choice's fade back
    assert (bar["on"], bar["fade"], bar["lead"], bar["tail"]) == (0, 150, 5, 5)  # its 5 ms waits (W3-R22)
    assert msg["voice"] == ir.AssetRef("src:data04014.arc/aa_0001:00000000000000c1")
    assert msg["flags"] == g.MsgFlags.WAIT | g.MsgFlags.LINE_END
    assert [f.token for f in lw.folded] == [0x141, 0x139]
    assert lw.texts[0].kind == "msg"
    play = next(iter(lw.unit.ops()))
    assert play["character"] == 0 and play["volume"] == lower_emit.FULL
    with pytest.raises(lower.LowerError, match="debug command"):  # refused: every refused command is the developer's
        lower_one(Asm().call(0x2E0, 0, 0, 0))


def test_transition_is_a_batch_and_choice_reads_its_array() -> None:
    """A transition's commit closes its batch; a choice takes its option array; ruling W3-R23: 0x16c sets the
    persistent state "choices fade the window" (a mode bit, not a flag one choice consumes), and the choice carries
    its window handling in the procedure's order (the fade out's times, then a hidden window's show), so no
    WINDOW_SHOW precedes it."""
    a = Asm(frame=36)
    a.call(0x280, "bg01", 1000)
    for k, text in enumerate(("o1", "o2")):
        a.line().t(LOCAL, 32).push(16 * k + 12).t(ADD).s(text).t(STORE, 2)
    a.call(0x16C, 1)
    a.line().t(LOCAL, 32).push(2).t(0x168).push(0).t(EQ).t(ADDR, ("label", "x")).t(JCC, 0)
    a.call(0x111).label("x")
    lw = lower_one(a)
    batch = [it for it in lw.unit.body if isinstance(it, ir.Batch)]
    assert batch and batch[0].commit.name == "COMMIT_FADE" and batch[0].camera is None
    mode = next(o for o in lw.unit.ops() if o.name == "MODE")
    assert (mode["mode"], mode["value"], mode["hold"]) == (g.Mode.CHOICE_FADES_WINDOW, 1, 0)
    choice = next(o for o in lw.unit.ops() if o.name == "CHOICE")
    assert choice["count"] == 2 and (choice["lead"], choice["fade"], choice["tail"]) == (5, 150, 5)
    assert (choice["show_fade"], choice["show_lead"], choice["show_tail"]) == (148, 0, 2)
    assert (choice["options_lead"], choice["options_fade"], choice["options_tail"]) == (5, 150, 5)  # W3-R57
    assert (choice["close_hold"], choice["close_tail"], choice["open_yields"]) == (120, 1, 2)
    assert "WINDOW_SHOW" not in names(lw.unit)
    assert choice["dst"] == ir.Val(g.ValKind.LWORK, 0)  # the handler also stores the result in local work 0
    jif = next(o for o in lw.unit.ops() if o.name == "JUMP_IF")
    assert jif["a"] == ir.Val(g.ValKind.LWORK, 0)


# ---- site keys, invariants ------------------------------------------------------------------------------------------


def test_site_keys_do_not_move_with_unrelated_changes() -> None:
    """ADR-0017: a site key is (file, revision, src, kind); lowering a file alone, beside another file, or after
    that other file changed gives the same keys (no unit numbering, ordering or helper op enters it)."""

    def keys(extra: Asm | None) -> list[ir.SiteKey | None]:
        main = Asm().call(0x140, "a", 0, 0, 1, 1).call(0x110, 500).call(0x111)
        units = {"one": specialize.specialize(parse(main), tuple(range(200, 256)))}
        if extra is not None:
            units["two"] = specialize.specialize(parse(extra), tuple(range(200, 256)))
        met = slots.replay(units, sorted(units))
        lw = lower.lower_unit("one", "0123456789abcdef", units["one"], RES, met)
        return [lw.unit.site_key(o) for o in lw.unit.ops()]

    base = keys(None)
    assert base == keys(Asm().call(0x111)) == keys(Asm().call(0x110, 7).call(0x111).call(0x111))
    assert [k.kind for k in base if k] == [1, 4, 5]


def test_inv_data_6_every_census_token_maps_or_is_refused() -> None:
    """INV-DATA-6 (gate part): the coverage map lists exactly the profile's judged tokens, every `op` command has
    a lowering rule, and nothing else has one."""
    cov = lower.load_coverage()
    assert {f"0x{t:03x}" for t in cov} == set(judgements.C)
    assert {t for t, c in cov.items() if c.decision == "op"} == set(lower._LOWER)


def test_inv_scr_5_one_resumable_op_per_command() -> None:
    """INV-SCR-5: each command yields at most one op with a site (a resumable op, SAVE_INFO, CALL: the runtime finds a
    site by its source offset alone); a unit with two fails."""
    lw = lower_one(Asm().call(0x140, "a", 0, 0, 1, 1).call(0x110, 10).call(0x111))
    srcs = [o.src for o in lw.unit.ops() if o.spec.resumable]
    assert len(srcs) == len(set(srcs)) == 3
    two = (ir.op("WAIT_CLICK", 8), ir.op("WAIT", 8, time=1, flags=0))
    with pytest.raises(ir.IrError, match="two ops with a site"):
        ir.Unit("u", "0123456789abcdef", two)


def test_inv_scr_6_no_register_live_across_a_wait() -> None:
    """INV-SCR-6: a register set before a waiting op and read after it fails the liveness check; one consumed
    before the wait passes."""
    r = ir.Val(g.ValKind.REG, 0)
    end = ir.Label("e")
    ok = (
        ir.op("RAND", 1, dst=r, n=ir.imm(3)),
        ir.op("JUMP_IF", 1, a=r, cmp=0, b=ir.imm(0), target=ir.LabelRef("e")),
        ir.op("WAIT_CLICK", 2),
        end,
        ir.op("RET"),
    )
    lower.check_registers(ir.Unit("u", "0123456789abcdef", ok))
    bad = (
        ir.op("RAND", 1, dst=r, n=ir.imm(3)),
        ir.op("WAIT_CLICK", 2),
        ir.op("JUMP_IF", 3, a=r, cmp=0, b=ir.imm(0), target=ir.LabelRef("e")),
        end,
        ir.op("RET"),
    )
    with pytest.raises(lower.LowerError, match="INV-SCR-6"):
        lower.check_registers(ir.Unit("u", "0123456789abcdef", bad))


def test_inv_scr_11_blocking_commands_get_wait_fx() -> None:
    """INV-SCR-11 / D5: `arg:8` set (0x380) is followed by WAIT_FX on its target; the argument unset, no wait; a
    lowering that drops the WAIT_FX fails the check. 0x151 carries its own wait (W3-R16), and the filter's procedure
    hides the window first only where the straight code does not know it hidden."""
    a = Asm().call(0x151).call(0x380, 0, 0, 0, 0, 256, 0, 500, 1).call(0x380, 0, 0, 0, 0, 0, 0, 500, 0)
    lw = lower_one(a)
    ops = list(lw.unit.ops())
    assert [o.name for o in ops] == ["WINDOW_HIDE", "FILTER", "WAIT_FX", "FILTER", "RET"]
    # the fade loop's 37 whole 4 ms ticks; one frame for the hand-off by the procedure's count (W3-R23)
    assert (ops[0]["fade"], ops[0]["lead"], ops[0]["tail"]) == (148, 1, 1)
    assert ops[2]["target"] == g.Target.FILTER and ops[2]["flags"] == 0
    first = [o.name for o in lower_one(Asm().call(0x380, 0, 0, 0, 0, 256, 0, 500, 1)).unit.ops()]
    assert first == ["WINDOW_HIDE", "FILTER", "WAIT_FX", "RET"]
    items = specialize.specialize(parse(a), tuple(range(200, 256)))
    broken = ir.Unit(
        "u", "0123456789abcdef", tuple(o for o in lw.unit.body if not (isinstance(o, ir.Op) and o.name == "WAIT_FX"))
    )
    e = lower_emit.Emit("u", 0, RES, {})
    with pytest.raises(lower.LowerError, match="INV-SCR-11"):
        lower.check_blocking(broken, e, items)


def test_inv_data_7_operand_keys() -> None:
    """INV-DATA-7 for scenario operands: a name resolves in its command's lookup group to the loaded entry's
    key (the same name in another group is another asset); a name with no entry fails with its site; a
    converter-made asset gets a derived key."""
    assert RES.asset("data02xxx.arc", "BS01", "s").identity == "src:data02010.arc/bs01:00000000000000b1"
    with pytest.raises(ResolveError, match="site 9"):
        RES.asset("data04xxx.arc", "bs01", "site 9")
    with pytest.raises(ResolveError, match="site 0x"):
        lower_one(Asm().call(0x1A5, "nobody_0001"))
    k = derived("frames", "", RES.asset("data02xxx.arc", "bg01", "s"))
    assert k.identity == "frames::src:data02000.arc/bg01:00000000000000a1"
    assert RES.character(RES.asset("data04xxx.arc", "bb_0001", "s")) == 1, "a speaker by a prefix, case alike"
    assert RES.character(RES.asset("data04xxx.arc", "aa_0001", "s")) == 0, "a speaker by its list's second prefix"
    assert Resolver.build(ENTRIES, SPEAKERS[:1]).character(RES.asset("data04xxx.arc", "bb_0001", "s")) == 1, (
        "a voice of no speaker's list: one past the speakers (never muted)"
    )


# ---- projection, motion (D3) ----------------------------------------------------------------------------------------


def test_factor_matches_the_note() -> None:
    """A-1 section 3.2's worked values at d = 640."""
    for z, s in ((-16000, 1703936), (-640, 131072), (-80, 73728), (0, 65536), (80, 58254), (320, 43690), (3200, 10922)):
        assert motion.factor(z << 16) == s


def test_tween_where_it_fits_track_where_the_depth_changes() -> None:
    body = motion.Body(400, 900, 200, 899, True, True)
    flat = motion.reference(motion.point(-300, 479, 0), motion.point(300, 479, 0), 5, 1000, body)
    assert motion.tween_fits(flat, 5, 1000, body)
    deep = motion.reference(motion.point(-300, 479, 0), motion.point(300, 479, -3200), 4, 1000, body)
    assert not motion.tween_fits(deep, 4, 1000, body)
    tr = motion.sampled(motion.point(-300, 479, 0), motion.point(300, 479, -3200), 4, 1000, body)
    assert tr.keyframes[0].time_ms == 0 and tr.keyframes[-1].scale == motion.factor(-3200 << 16)
    assert tr.keyframes[-1].time_ms == 1000 and tr.keyframes[-2].time_ms < 1000  # it ends at the move's time (W3-R38)
    assert len(tr.keyframes) <= 2 * len(deep)
    ts = motion.instants(1000)
    for t, r in zip(ts, deep, strict=True):  # every vblank within the tolerance of the linear keyframes
        k = max([0] + [i for i, kf in enumerate(tr.keyframes) if kf.time_ms <= t])
        a, b = tr.keyframes[k], tr.keyframes[min(k + 1, len(tr.keyframes) - 1)]
        f = 0.0 if b.time_ms == a.time_ms else (t - a.time_ms) / (b.time_ms - a.time_ms)
        assert abs(a.x + (b.x - a.x) * f - r.x) <= motion.TOLERANCE


# ---- the object replay ------------------------------------------------------------------------------------------


def _setup(a: Asm, slot: int, pic: str, x: int, commit: int = 1) -> Asm:
    return a.call(0x2C0, slot, pic, x, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 3, 500, commit)


def test_replay_forms_and_the_cross_fade_form() -> None:
    """W3-R1: a set-up meeting an empty slot or a new placement is OBJ_SET with fade_out_shown; one meeting the
    same placement is the cross-fade form (OBJ_TWEEN staged before OBJ_XFADE); a take-off frees the slot."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    _setup(a, 0, "bs02", 0)
    _setup(a, 0, "bs01", 100)
    a.call(0x2C8, 0, 0, 0, 0, 0, 0, 300, 1)
    _setup(a, 0, "bs02", 100)
    lw = lower_one(a)
    seq = [o.name for o in lw.unit.ops() if o.name.startswith("OBJ_")]
    assert seq == ["OBJ_SET", "OBJ_TWEEN", "OBJ_XFADE", "OBJ_SET", "OBJ_REMOVE", "OBJ_SET"]
    first = next(o for o in lw.unit.ops() if o.name == "OBJ_SET")
    assert first["flags"] == g.ObjFlags.STAGED | g.ObjFlags.FADE_OUT_SHOWN and first["obj"] == g.LIMITS["sprites"]
    assert first["scale"] == motion.ONE and first["origin_x"] == motion.px(200)


def test_replay_keeps_a_slot_across_units_and_frees_with_kept_properties() -> None:
    """A slot keeps its state across a called unit; a take-off keeps draw style, priority and origin (W3-R3)."""
    callee = specialize.specialize(parse(_setup(Asm(), 1, "bs01", 0)), tuple(range(200, 256)))
    main_asm = Asm().call(0x0F0, "callee")
    _setup(main_asm, 1, "bs01", 0)
    main_asm.call(0x2C8, 1, 0, 0, 0, 0, 0, 0, 1)
    _setup(main_asm, 1, "bs01", 0)
    main = specialize.specialize(parse(main_asm), tuple(range(200, 256)))
    met = slots.replay({"main": main, "callee": callee}, ["main"])
    calls = [k for k, it in enumerate(main) if isinstance(it, specialize.SCall) and it.token == 0x2C0]
    first, last = ({m for m in met[("main", k)] if not isinstance(m, slots.Applied)} for k in calls)
    assert all(isinstance(s, slots.Bust) for s in first)
    (freed,) = last
    assert freed == slots.Freed(0, 3, 0, 0, "bs01")


# ---- the rest of part A (rulings W3-R5) -----------------------------------------------------------------------------


def _obj_ops(lw: lower.Lowered) -> list[ir.Op]:
    return [o for o in lw.unit.ops() if o.name.startswith("OBJ_")]


def test_staged_depth_move_is_a_staged_track() -> None:
    """W3-R5 (b): a staged bust-shot move no OBJ_TWEEN reproduces (a depth change) is an OBJ_TRACK with the
    staged flag, its angle a staged OBJ_TWEEN beside it; a take-off moving in depth stages its track and its
    OBJ_REMOVE together; nothing is pending."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    a.call(0x2C2, 0, 0, 300, 0, -3200, 10, 1000, 0)
    a.call(0x2DC, 0)  # committed before the take-off stages its own change (one staged record per slot, W3-R20)
    a.call(0x2C8, 0, 1, -300, 0, -800, 0, 700, 0)
    lw = lower_one(a)
    seq = [(o.name, o["flags"]) for o in _obj_ops(lw)]
    staged = int(g.ObjFlags.STAGED)
    assert seq[1:] == [
        ("OBJ_TRACK", staged),
        ("OBJ_TWEEN", staged),
        ("OBJ_TRACK", staged),
        ("OBJ_TWEEN", staged),
        ("OBJ_REMOVE", staged),
    ]
    move = _obj_ops(lw)[2]
    assert move["props"] == g.TweenProps.ANGLE and move["angle"] == motion.angle(10)
    tr = lw.tracks[_obj_ops(lw)[1]["track"].identity]  # type: ignore[union-attr]
    assert tr.keyframes[-1].scale == motion.factor(-3200 << 16)
    assert not lw.pending and lw.tweens["0x2c2:staged-track"] == lw.tweens["0x2c8:staged-track"] == 1


def test_zoom_steps_at_the_frame_after_its_tween() -> None:
    """W3-R5 (a), A-1 section 3.3: 0x2ca holds the old drawn scale through the tween's last vblank and shows
    the new one from the next (a staged track of the scale only); no duration sets it at once; on an empty
    slot only the staged record, an OBJ_TWEEN selecting no property (W3-R44); a later bust-shot command on the
    zoomed slot fails (the zoom is not carried); its commit has no lead and no tail (W3-R25: the controller starts
    in the commit's pass and ends the zoom without a present)."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    a.call(0x2CA, 0, 10300, 300, 1).call(0x2CA, 0, 10000, 0, 1).call(0x2CA, 1, 12000, 300, 1)
    lw = lower_one(a)
    track, tween, empty = _obj_ops(lw)[1:]
    assert empty.name == "OBJ_TWEEN" and empty["props"] == 0 and empty["flags"] == g.ObjFlags.STAGED
    assert track.name == "OBJ_TRACK" and track["flags"] == g.ObjFlags.STAGED
    tr = lw.tracks[track["track"].identity]  # type: ignore[union-attr]
    end = motion.instants(300)[-1]
    assert tr.props == g.TweenProps.SCALE
    assert [(k.time_ms, k.scale) for k in tr.keyframes] == [
        (0, motion.ONE),
        (math.ceil(end), motion.ONE),
        (math.floor(end + motion.VBLANK_MS), 67502),
    ]
    assert tween.name == "OBJ_TWEEN" and tween["time"] == ir.imm(0) and tween["scale"] == motion.ONE
    assert tween["props"] == g.TweenProps.SCALE
    body = [o for it in lw.unit.body for o in (it.ops() if isinstance(it, ir.Batch) else [it])]
    commits = [o["tail"] for o in body if isinstance(o, ir.Op) and o.name == "COMMIT_NOW"]
    assert commits[0] == 1 and set(commits[1:]) == {0}  # the set-up's commit, then the zooms
    b = Asm()
    _setup(b, 0, "bs01", 0)
    b.call(0x2CA, 0, 10300, 300, 1).call(0x2C2, 0, 0, 100, 0, 0, 0, 500, 1)
    with pytest.raises(lower.LowerError, match="zoomed"):
        lower_one(b)


def test_negative_picture_change_duration_is_the_end_state_at_once() -> None:
    """W3-R5 (1), A-8 section 3.2: a 0x2c6 duration <= 0 is a cross-fade of no time, not a pending fact."""
    a = Asm()
    _setup(a, 0, "bs01", 0)
    a.call(0x2C6, 0, "bs02", -1, 1)
    lw = lower_one(a)
    xf = next(o for o in lw.unit.ops() if o.name == "OBJ_XFADE")
    assert xf["time"] == 0 and not lw.pending


def _level_ops(lw: lower.Lowered) -> list[tuple[str, int, int | None]]:
    """(op, opacity, time) of the bust-shot ops that set or tween the opacity."""
    out: list[tuple[str, int, int | None]] = []
    for o in lw.unit.ops():
        op = o.name
        if op == "OBJ_SET" or (op == "OBJ_TWEEN" and o["props"] == g.TweenProps.OPACITY):
            t = o["time"] if op == "OBJ_TWEEN" else None
            out.append((op, int(o["opacity"]), t.payload if isinstance(t, ir.Val) else None))  # type: ignore[arg-type]
    return out


def test_slot_level_is_the_target_of_the_next_staged_change() -> None:
    """Ruling W3-R6 (judgement 0x2f8): the slot's level (a transparency) is the target of its next staged change
    of any kind, read once, else the slot keeps its level (0 on an empty slot). A new placement fades in to the
    complement; a picture change tweens the opacity apart on curve 0, staged; a change that keeps the level
    adds nothing; a take-off clears the level for the next set-up; nothing is pending."""
    a = Asm()
    a.call(0x2F8, 0, 64)
    _setup(a, 0, "bs01", 0)
    a.call(0x2F8, 0, 128).call(0x2C6, 0, "bs02", 500, 1)
    a.call(0x2C6, 0, "bs01", 500, 1)  # keeps the level 128: no opacity tween
    _setup(a, 0, "bs02", 100)  # a new placement at the slot's level
    a.call(0x2C8, 0, 0, 0, 0, 0, 0, 300, 1)
    _setup(a, 0, "bs01", 0)
    lw = lower_one(a)
    full = lower_emit.FULL
    assert _level_ops(lw) == [
        ("OBJ_SET", full - 64, None),
        ("OBJ_TWEEN", full - 128, 500),
        ("OBJ_SET", full - 128, None),
        ("OBJ_SET", full, None),
    ]
    tween = next(o for o in lw.unit.ops() if o.name == "OBJ_TWEEN" and o["props"] == g.TweenProps.OPACITY)
    assert tween["curve_move"] == curves.curve_ref(0) and tween["flags"] == g.ObjFlags.STAGED
    assert not lw.pending and not lw.awaiting


def test_a_level_that_differs_by_path_waits_for_the_timeline() -> None:
    """W3-R6: a staged change whose target level differs between paths goes to `awaiting`."""
    a = Asm()
    a.line().push(5).t(0x0E7).push(0).t(EQ).t(ADDR, ("label", "plain")).t(JCC, 0)
    a.call(0x2F8, 0, 64)
    _setup(a, 0, "bs01", 0)
    a.line().t(ADDR, ("label", "join")).t(JMP)
    a.label("plain")
    _setup(a, 0, "bs01", 0)
    a.label("join").call(0x2C6, 0, "bs02", 500, 1)
    lw = lower_one(a)
    assert [p.what for p in lw.awaiting] == ["level-differs"]


def test_a_level_value_left_at_a_label_fails() -> None:
    """A 0x2f8 value not consumed in its straight code (its change reached on another path too) fails."""
    a = Asm()
    a.line().push(5).t(0x0E7).push(0).t(EQ).t(ADDR, ("label", "x")).t(JCC, 0)
    a.call(0x2F8, 0, 64)
    a.label("x")
    _setup(a, 0, "bs01", 0)
    with pytest.raises(lower.LowerError, match="0x2f8"):
        lower_one(a)


def test_a_clock_computed_duration_is_the_tween_time() -> None:
    """W3-R6 (A-R6): a sprite move whose duration the game computes from the clock lowers to OBJ_TWEEN with that
    variable as its time; a computed duration on a move that changes the depth fails."""

    a = Asm(frame=8)
    a.call(0x300, 1, "bs01", 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0, 5, 0, 0)
    a.line().t(LOCAL, 4).t(0x12C).t(STORE, 2)
    a.line().push(0).push(5000).t(LOCAL, 4).t(LOAD, 2).t(SUB)  # wait 0; duration 5000 - local
    for v in (0, 0, 0, 0, 0, -900, 0, 1):  # arguments 8 .. 1, the first on top
        a.push(v)
    a.t(0x308)
    lw = lower_one(a)
    (move,) = [o for o in lw.unit.ops() if o.name == "OBJ_TWEEN"]
    assert isinstance(move["time"], ir.Val) and move["time"].kind == g.ValKind.REG
    calc = next(o for o in lw.unit.ops() if o.name == "CALC")
    assert calc["dst"] == move["time"] and calc["a"] == ir.imm(5000) and calc["op"] == g.Calc.SUB
    deep = Asm(frame=8)
    deep.call(0x300, 1, "bs01", 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0, 5, 0, 0)
    deep.line().t(LOCAL, 4).t(0x12C).t(STORE, 2)
    deep.line().push(0).push(5000).t(LOCAL, 4).t(LOAD, 2).t(SUB)
    for v in (0, 0, 0, 0, -320, -900, 0, 1):
        deep.push(v)
    deep.t(0x308)
    with pytest.raises(lower.LowerError, match="depth"):
        lower_one(deep)


def test_sprite_transparency_and_a_linear_level_fade() -> None:
    """The game's sprite level is a transparency (0 opaque): 0x300 sets the complement as the opacity; 0x308 on a
    curved path fades the level linearly in an OBJ_TWEEN of its own (A-8 section 2.3); on a sprite not shown it
    lowers to nothing."""
    a = Asm()
    a.call(0x300, 3, "bs01", 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 56, 5, 0, 0)
    a.call(0x308, 3, 100, 0, 0, 0, 0, 1, 0, 400, 0)
    a.call(0x308, 4, 100, 0, 0, 0, 0, 1, 0, 400, 0)
    lw = lower_one(a)
    put, move, fade = _obj_ops(lw)
    assert put["opacity"] == lower_emit.FULL - 56
    assert move["props"] == g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE
    assert move["curve_move"] == curves.curve_ref(1)
    assert fade["props"] == g.TweenProps.OPACITY and fade["opacity"] == lower_emit.FULL
    assert fade["curve_move"] == curves.curve_ref(0)


def test_flipbook_from_its_procedure() -> None:
    """0x302's argument layout (the game's procedure): the patterns side by side make a flipbook asset keyed by
    count and interval; position, origin and depth project as for 0x300 on one pattern's width; transparency,
    priority, draw style and fade as 0x300's; its wait argument blocks (WAIT_FX); a mask, a width the count does
    not divide or a style other than a loop is refused. Ruling W3-R34: the procedure frees the slot's animation
    before the set-up and hands the animation's start to the game's animation manager after it (OBJ_SET's `free` and
    `start`); ruling W3-R36: a call that waits for its fade fails, its procedure starting the animation after that
    wait (sub_0114 then sub_311b), where `start` runs after the op."""
    args: list[int | str] = [5, "fb01", 2, 100, 1, 0, 0, 0, -640, 200, 150, 0, 1, 1, 0, 64, 18, 500, 0]
    lw = lower_one(Asm().call(0x302, *args))
    (put,) = _obj_ops(lw)
    assert names(lw.unit) == ["OBJ_SET", "RET"]
    assert (put["free"], put["start"]) == (procedures.ANIMATION_SETUP_FREE, procedures.ANIMATION_START) == (1, 1)
    assert put["asset"] == ir.AssetRef("flipbook:2,100:src:data02020.arc/fb01:00000000000000d1")
    body = motion.Body(400, 300, 200, 150, True, False)
    pl = motion.place(motion.point(0, 0, -640), body)
    assert (
        (put["x"], put["y"], put["scale"])
        == (round(pl.x), round(pl.y), round(pl.scale))
        == (
            motion.px(640),
            motion.px(480),
            2 * motion.ONE,
        )
    )
    assert put["origin_x"] == motion.px(200) and put["opacity"] == lower_emit.FULL - 64
    assert put["key"] == 16 + 18 and put["fade"] == 500 and not lw.pending  # the engine priority (A-13)
    for k, v, why in ((18, 1, "waits for its fade"), (5, "mk01", "mask"), (4, 3, "sequence style"), (2, 3, "pattern")):
        bad = list(args)
        bad[k] = v
        if why == "pattern":
            bad[1] = "fb03"
        with pytest.raises(lower.LowerError, match=why):
            lower_one(Asm().call(0x302, *bad))


def test_rule_masks_are_the_mask_pictures_themselves() -> None:
    """Ruling LR-67 (the rule mask's polarity): analysis note A-17 section 5.2 writes the ramp in the mask picture's own
    byte, the procedures' inversion folded in, so 0x281, 0x289 and 0x241 hand COMMIT_RULE and BG_RULE the mask picture
    as it is (the seed: the inverted derived asset the lowering made before, which reversed every reveal)."""
    a = Asm().call(0x281, "bg01", "mk01", 0, 0, 1000).call(0x289, "mk01", 0, 4, 800)
    lw = lower_one(a.call(0x241, "bg01", "mk01", 0, 600, 0))
    masks = [o["mask"] for o in lw.unit.ops() if o.name in ("COMMIT_RULE", "BG_RULE")]
    assert masks == [ir.AssetRef("src:data02030.arc/mk01:00000000000000e1")] * 3, (
        "rule mask polarity: a transition names a derived (inverted) mask, not the mask picture A-17 5.2's ramp reads"
    )


def test_a_music_stop_hands_its_fade_to_the_monitor_only_without_wait() -> None:
    """Ruling W3-R24 (MUS_STOP's hold): the stop without wait hands the fade to the game's music monitor and yields
    until it takes it (`procedures.MUSIC_STOP_HANDOFF`, census 200e6c0b8c2c7e73:142-148); with wait it waits the fade's
    time instead (no hand-off); the fixed-fade stop hands nothing over (:118-129)."""
    (handed,) = list(lower_one(Asm().call(0x185, 0, 1000, 0)).unit.ops())[:1]
    assert (handed["fade"], handed["flags"], handed["hold"]) == (1000, 0, 1)
    (waited,) = list(lower_one(Asm().call(0x185, 0, 1000, 1)).unit.ops())[:1]
    assert (waited["flags"], waited["hold"]) == (g.StopFlags.WAIT, 0)
    (fixed,) = list(lower_one(Asm().call(0x184, 0)).unit.ops())[:1]
    assert fixed.name == "MUS_STOP" and fixed["hold"] == 0


def test_the_chapter_menu_plays_its_own_music_around_menu(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling LR-52: the chapter menu's music is the game's menu procedure's (8841e50a96ff1b7a:643-681), lowered as the
    ordinary music ops around MENU: MUS_PLAY on BGM channel 0 at full level at once, MUS_STOP with its 500 ms fade and
    no hold after it, which takes no time, so the menu's result may stay in a register across it (INV-SCR-6); none when
    the copy lacks the file (seeded: the music not emitted, the stop's fade not the procedure's, the stop waiting)."""
    from utsusemi.bgi.profiles.subahibi import procedures
    from utsusemi.common import fnv1a64

    music = Entry("data05001.arc", "m01", ("data05xxx.arc",), "bgm", "", "src:data05001.arc/m01:0000000000000051")
    res = Resolver.build((*ENTRIES, music), SPEAKERS)
    monkeypatch.setattr(procedures, "CHAPTER_MENU_MUSIC", fnv1a64(music.key.encode()))
    a = Asm(frame=36)
    a.line().t(0x169).push(0).t(EQ).t(ADDR, ("label", "x")).t(JCC, 0)
    a.call(0x111).label("x")
    ops = [o for o in lower_one(a, res=res).unit.ops() if o.name in ("MUS_PLAY", "MENU", "MUS_STOP")]
    assert [o.name for o in ops] == ["MUS_PLAY", "MENU", "MUS_STOP"], "the menu's music is not around MENU"
    play, _, stop = ops
    assert play["asset"] == ir.AssetRef(music.key) and (play["ch"], play["volume"], play["fade"]) == (0, 256, 0)
    assert (stop["ch"], stop["fade"], stop["flags"], stop["hold"]) == (0, 500, 0, 0)
    assert [o.name for o in lower_one(a).unit.ops() if o.name.startswith("MUS_")] == [], "music the copy lacks"
