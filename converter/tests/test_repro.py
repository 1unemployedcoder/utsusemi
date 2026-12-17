# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""INV-CONV-1: the same inputs give byte-identical outputs, whatever the hash seed. Every command of
today's converter that writes outputs from synthetic data - inventory, census, coverage, evidence, the
command table, extract, align with its profile tables (pictures.json with several differing pictures,
so its row order is exercised; decode.json from the inventories of both copies), the UI list and the
review list, the channel measurements of the sounds, and the synthetic package of the back end (`convert
--synthetic`: every pack and the manifest, T-REPRO-SYNTH) - runs on the same synthetic copies twice, each time in a
fresh interpreter with another PYTHONHASHSEED, into the same folders; every output file and every JSON document
printed must be equal byte for byte.
A set iteration or a wall-clock value that reached an output would differ here (G-DET-1's runtime half;
`lint.py det` is the static half).

Not run here, and why: `list` writes no file (its document is tested in test_cli.py); `play`, `trace`
and `playthrough` run the reference player, which needs a built player and a real copy - what they
write is the player's output, and their command layer is tested in test_cli.py on summaries of the
player's shape."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import synthetic
from utsusemi.bgi.arc import build_archive

DRIVER = (
    """
import json, os, sys
if os.environ.get("UTSUSEMI_UB_DIR"):  # the gate's X-UB-1 run (conftest.py): the sanitizer build's _native
    import utsusemi.bgi
    utsusemi.bgi.__path__.insert(0, os.environ["UTSUSEMI_UB_DIR"])
"""
    + synthetic.PROFILE_NAMES
    + """
from utsusemi import cli
for argv in json.loads(sys.argv[1]):
    code = cli.run(argv)
    if code:
        sys.exit(f"{argv[0]} exited {code}")
"""
)
SEEDS = ("1", "2718281828")


def _commands(root: Path, jp: Path, en: Path, openbgi: Path) -> list[list[str]]:
    out, census, ob = root / "out", root / "out" / "census", str(openbgi)
    cj = str(census / "census.json")
    profile = ["--profile", str(out / "profile"), "--openbgi", ob]
    fast = ["--no-deep-audio", "--no-movie-decode"]
    inventories = ["--jp-inventory", str(out / "inventory" / "inventory.json")]
    inventories += ["--en-inventory", str(out / "inventory-en" / "inventory.json")]
    argvs = [
        ["inventory", "--game", str(jp), "--out", str(out / "inventory"), *fast],
        ["inventory", "--game", str(en), "--jp", str(jp), "--out", str(out / "inventory-en"), *fast],
        ["census", "--game", str(jp), "--out", str(census), "--openbgi", ob, "--no-decompile", "--no-programs"],
        ["coverage", "--game", str(jp), "--census", cj, "--out", str(census)],
        ["evidence", "--census", cj, "--traces", str(root / "traces"), "--out", str(census), "--root", str(root)],
        ["commands", "--census-dir", str(census)],
        ["extract", str(jp / "data02000.arc"), "--out", str(out / "extract"), "--convert"],
        ["extract", str(jp / "data03000.arc"), "--out", str(out / "extract"), "--convert"],
        ["align", "--jp", str(jp), "--en", str(en), "--out", str(out / "align"), *inventories, *profile],
        [
            "channels",
            "--inventory",
            str(out / "inventory" / "inventory.json"),
            "--game",
            str(jp),
            "--out",
            str(out / "ch"),
        ],
        ["convert", "--synthetic", "--out", str(out / "package")],
    ]
    return [[*a, "--json"] for a in argvs]


def _more_pictures(jp: Path, en: Path) -> None:
    """A picture archive in both copies whose pictures all differ (an event CG, a caption, a UI picture), so
    that pictures.json holds several rows."""
    names = ["ev0002", "scene26", "sgbutton"]
    (jp / "data02001.arc").write_bytes(build_archive([(n, synthetic.picture(10 + i)) for i, n in enumerate(names)]))
    (en / "data02001.arc").write_bytes(build_archive([(n, synthetic.picture(20 + i)) for i, n in enumerate(names)]))


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_outputs_are_byte_identical_whatever_the_hash_seed(tmp_path: Path) -> None:
    jp = synthetic.write_copy(tmp_path / "jp", "jp")
    en = synthetic.write_copy(tmp_path / "en", "en")
    openbgi = synthetic.fake_openbgi(tmp_path / "tools")
    _more_pictures(jp, en)
    (tmp_path / "traces").mkdir()
    commands = json.dumps(_commands(tmp_path, jp, en, openbgi))
    runs = []
    for seed in SEEDS:
        shutil.rmtree(tmp_path / "out", ignore_errors=True)
        env = dict(os.environ, PYTHONHASHSEED=seed, UTSUSEMI_OPENBGI=str(openbgi))
        p = subprocess.run(
            # -B: no bytecode caches in the tree (-I ignores PYTHONDONTWRITEBYTECODE, which the gate sets)
            [sys.executable, "-I", "-B", "-c", DRIVER, commands],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert p.returncode == 0, p.stderr[-2000:]
        runs.append((p.stdout, _snapshot(tmp_path / "out")))
    (out1, files1), (out2, files2) = runs
    assert len(out1.splitlines()) == len(json.loads(commands))  # one JSON document per command
    assert files1.keys() == files2.keys()
    assert {"profile/ui.json", "profile/decode.json", "census/census.json", "inventory/inventory.json"} <= files1.keys()
    assert {"ch/channels.json", "align/pictures.md"} <= files1.keys()
    assert {"package/manifest.json", "package/script00.usp", "package/bg00.usp"} <= files1.keys()  # T-REPRO-SYNTH
    assert len(json.loads(files1["profile/pictures.json"])["rows"]) >= 3
    assert [k for k in files1 if files1[k] != files2[k]] == []
    assert out1 == out2


# The middle's order-sensitive passes on synthetic units, in a fresh interpreter per hash seed (what `convert
# --synthetic` above never runs: its script is built by hand, not lowered): pass 9's sessions, the remainder's from
# the replay's entry states, the placements, releases and inserted `PRELOAD`s (`cli.preload._plan`, `ir.preload`;
# preload.json's rows and counts) and pass 10's verdicts by site where hardware runs measured the frames
# (`ir.pricing.finish`, cost.json's `measured`). Prints one JSON document.
MIDDLE = """
import json, sys
sys.path.insert(0, sys.argv[1])
from fractions import Fraction
from types import SimpleNamespace
from pinsets import BG, FRAMES, TABLE, TILES, A, B, M, obj_set, unit
from test_cost import COSTS
from utsusemi.cli import preload as cp
from utsusemi.cli import preload_facts as cpf
from utsusemi.cli import timeline as clt
from utsusemi.gen import ops as g
from utsusemi.ir import cost, preload, pricing, residency, span
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

# pass 9: paths a flag decides, each showing other pictures, entered by the replay in several states (sets of
# assets, uses and states are what the plan walks)
clt.seen_reads = lambda game, layouts: {}
flag = lambda k: ir.Val(g.ValKind.GFLAG, k)
body = []
for k, (one, two) in enumerate(((A, B), (BG, M), (B, A), (M, BG))):
    n = 10 * k
    body += [ir.op("JUMP_IF", n + 1, a=flag(k), cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef(f"b{k}")),
             obj_set(n + 2, one), obj_set(n + 3, two, obj=1), ir.op("JUMP", n + 4, target=ir.LabelRef(f"e{k}")),
             ir.Label(f"b{k}"), obj_set(n + 5, two), obj_set(n + 6, one, obj=1), ir.Label(f"e{k}"),
             ir.op("WAIT", n + 7, time=10, flags=0)]
# then a diffusion at full level over three shown pictures: one item pins their three variants at once
on = ir.op("DIFFUSE", 50, step=0, level=256, time=0, strength=64, flags=0)
body += [obj_set(47, B), obj_set(48, M, obj=1), obj_set(49, A, obj=2), on,
         ir.op("DIFFUSE_OFF", 51, time=0, lead=0, tail=0), ir.op("WAIT_FX", 52, target=0x113, flags=0)]
variants = {"main": {(p.identity, 0): "diffuse:7,6,0:" + p.identity for p in (A, B, M)}}
units = {"main": unit(*body)}
used = frozenset({("main", 10 * k + j, a.identity) for k in range(4) for j in (5, 6) for a in (A, B, BG, M)})
states = frozenset({(((int(g.ValKind.GFLAG), k), 1),) for k in range(4)} | {()})
game = SimpleNamespace(menus={}, reach=SimpleNamespace(entries={"main": states}, reached={}))
pins = residency.Pins({"main": units["main"].body}, {}, variants, [residency.Sizes(FRAMES, TABLE, TILES)],
                      clock=span.Clock({}))
plan, sessions, starts, doc = cp._plan(units, (game, {}), pins, tl.Pacing({}, Fraction(45)),
                                       (cp._Played({}, {}, {}), used))
placed = preload.at_command_starts(plan.placements.values(), units)
released = preload.releases(placed, units)
rewritten, _ = preload.insert(units, preload.at_items([*placed, *released]))
pass9 = {"rows": cpf.rows([*placed, *released]), "coverage": doc, "starts": [[repr(m) for m in s] for s in starts],
         "body": [repr(it) for it in rewritten["main"].body]}

# per site two frames the model prices over the budget, one drawing a class-C pair that a run drew in class X: that
# run measured the frame without it alone, so each frame has its own measured time and the site one verdict
sites = [("main", k) for k in range(16)]
at, pairs, moved = {}, {}, set()
for unit, k in sites:
    layer = cost.Layer("background", f"bg{k}", 2_000_000)
    fade = cost.Fade(unit, f"old{k}", f"new{k}", 100_000, 400)
    at[(unit, k)] = {cost.Stack((layer,), (fade,), ()), cost.Stack((layer,), (), ())}
    pairs.setdefault(unit, {})[(fade.old, fade.new)] = SimpleNamespace(method=cost.C)
    moved.add((unit, fade.old, fade.new))
c = SimpleNamespace(at=at, pairs=pairs, costs=COSTS, culled=lambda st, site: [cost.bound(st)], geos={},
                    bounds={"lights": {}, "streaks": {}}, unsized=set())
runs = (pricing.Run(dict.fromkeys(sites, 4.7), frozenset(moved), frozenset()),
        pricing.Run(dict.fromkeys(sites, 4.6), frozenset(), frozenset()))
res = pricing.finish(c, measured=pricing.Measured(runs))
print(json.dumps({"preload": pass9, "measured": [[list(site), p] for site, p in res.measured.items()]}))
"""


def test_the_middle_passes_are_byte_identical_whatever_the_hash_seed() -> None:
    """INV-CONV-1 over the lowering's middle (T-REPRO-SYNTH's half that `convert --synthetic` cannot reach): the
    passes whose sets of frames, sites and assets decide what they write run on the same synthetic units under two
    hash seeds and print the same bytes. Pass 9: the plan's sessions with the remainder's, its placements, releases and
    inserted ops (a set of assets or entry states walked in its own order would differ). Pass 10: a site the PSP
    measured within the budget whose frames the runs
    measured at different times (a run that drew one frame's pair in class X measured only the other) records one
    measured time, whichever frame its set of frames yields first (ruling LR-368: two `lower` runs on the same inputs
    recorded different PSP p99s at sites of cost.json)."""
    outs = []
    for seed in SEEDS:
        env = dict(os.environ, PYTHONHASHSEED=seed)
        p = subprocess.run(
            [sys.executable, "-I", "-B", "-c", MIDDLE, str(Path(__file__).parent)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert p.returncode == 0, p.stderr[-2000:]
        outs.append(p.stdout)
    doc1, doc2 = (json.loads(o) for o in outs)
    assert len(doc1["measured"]) == 16, "every site measured within the budget is listed"
    assert doc1["preload"]["rows"] and doc1["preload"]["coverage"]["remainder_sessions_kept"], "pass 9 placed loads"
    assert doc1["preload"] == doc2["preload"], "pass 9: the same sessions, placements and inserted ops"
    assert [r for r in doc1["measured"] if r not in doc2["measured"]] == [], "the same measured time at every site"
    assert outs[0] == outs[1]
