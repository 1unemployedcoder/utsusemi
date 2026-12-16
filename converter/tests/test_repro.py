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
