# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Judgements on the scenario commands of the JP copy (Stage 1, wave 3): meaning, parameters,
staging, primitives and timing, interactions, category, a first PSP classification, citations.

Written by hand from the decompiled handlers (the census's programs, cited as `<FNV-1a 64 of the
program's file name>:<line>`, which `tools/gamenames.py cite` resolves) and the traces (cited by the
generated evidence: trace:line). Numbers that the census, the coverage or the evidence state (counts,
observed ranges, durations) are not typed here;
the constants below are the handlers' own (range checks, slot numbers) and are cited.

This is the BGI front end's knowledge of the game's commands (part of the game profile: our own
words, identifiers and citations, never game text - tests/test_profile.py). `utsusemi commands`
writes `judgements()` as judgements.json into the census folder (outside the repository) and
builds the command table from it; `commands --check` fails when that file is not this rendering.
"""

from typing import Any

from . import effects, scene, system, text_audio

# the parts, in the order their commands are judged (the order of judgements.json)
PARTS = (text_audio, scene, effects, system)
C: dict[str, dict[str, Any]] = {tok: kw for p in PARTS for tok, kw in p.T.c.items()}

# the scenario files with a role of their own, by the hash of their names (utsusemi.common.name_hash; ruling LR-77)
FILES = {
    "f9e6e6ef197c2b25": "debug: the title runs Test instead of Main only while a debug flag is set "
    "(01b1723b5f91e89c:197); it is "
    "a script picker (file_dialog)",
    "2e9216696d8447f0": "a developer tool (a position checker: drag bust-shots/sprites with the mouse and print their "
    "position), "
    "imported by three files but never called (census: callfn targets 0)",
    "803a0b6401936de5": "run by the title's CG gallery (8ba14d69f5ae208f, 8ba14d69f5ae208f:4), not by a scenario",
    "66b7594e6fdace7a": "run by the title's scene replay (8ba14d69f5ae208f mode 1), not by a scenario",
    "fd29ee12a979cb69": "the title's extra story (01b1723b5f91e89c:197 area), unlocked after the game",
    "fa7005f6fc495b78": "run by the title before its menu (the maker logo)",
}
for f in (
    "a6d23cfbfc9f2ce8",
    "342b808d8f22530a",
    "34137c8d8f0dba5d",
    "c53f8349f07c5423",
    "7c18c060af0e9613",
    "20db6b5428a2eaa8",
    "20c35954288e3a31",
    "88fcd7b120751eff",
    "e24ba00afd5268b9",
    "d363b42eb6ad415f",
    "d348cf2eb696a788",
    "4ca1c83b956bf4b8",
    "ce2c3e75650a4ad4",
    "8844efa151761fb4",
    "3eeda3f04eaa58b5",
    "f8842bda051a5e5c",
    "405db53a13c0d62c",
    "405db23a13c0d113",
    "20027ead142e48db",
    "b3386c67e2d8db56",
    "a27dcda814038229",
    "2e849aa81fd106ae",
    "9e8d692f45a32e09",
    "8a738e37d505fa65",
    "b5c9493c052f25d7",
):
    FILES[f] = (
        "a scene-replay file (0236c1376bc1e4a3), entered from the title's replay menu (66b7594e6fdace7a), not by a "
        "scenario"
    )

# the developer's files (not ported): the coverage and the alignment count them apart
DEBUG_FILES = ("f9e6e6ef197c2b25", "2e9216696d8447f0")

# the fan translation (the KoHD patch, ADR-0037): the scenario file it translates (the patch holds its translation
# under the JP file's name; the module text of utsusemi.bgi.align calls it the KoHD scene file) and its readme
KOHD_FILE = "fd29ee12a979cb69"
# the file the title runs before its menu (the maker logo): where a run's lasting state is written for the title
LOGO_FILE = "fa7005f6fc495b78"
KOHD_README = "fb9d51f450004448"

# the JP-only files whose lines are lines of KOHD_FILE (ADR-0037): aligned to it across files, their English from
# its fan translation (the KoHD patch)
KOHD_CROSS_FILES = ("b5c9493c052f25d7",)

# the census's statement anomalies ("leftover data unattributed", census.json totals.anomalies), per file and token
# offset, each with its explanation (converter.md section 2: the lowering fails on an unexplained one)
ANOMALIES = {
    "2e9216696d8447f0": dict.fromkeys(
        (0x164, 0x19C, 0x1D4),
        "an expression statement of the developer's position tool: it computes the address of a field of a local "
        "array element and discards it (no command, no store), so it has no effect; the file is never called and "
        "not lowered",
    ),
}

UNOBSERVED = {
    "0x2e0": "debug only: its only sites are in 2e9216696d8447f0 (the position tool, never called)",
    "0x320": "debug only: 2e9216696d8447f0",
    "0x104": "debug only: 2e9216696d8447f0",
    "0x12d": "debug only: 2e9216696d8447f0",
    "0x081": "debug only: 2e9216696d8447f0",
    "0x090": "debug only: 2e9216696d8447f0",
    "0x091": "debug only: 2e9216696d8447f0",
    "0x098": "debug only: 2e9216696d8447f0",
    "0x0f9": "debug only: 2e9216696d8447f0",
    "0x0fc": "debug only: the Test scenario",
    "0x139": (
        "gallery only: 803a0b6401936de5 is run by the title's CG gallery (8ba14d69f5ae208f), on the title's second "
        "page (indices 2/9 toggle the page, 01b1723b5f91e89c:156), whose buttons the global flags 220/221/101..103 "
        "enable (01b1723b5f91e89c:102). `trace --title-button 5` with the end-of-game lasting state written at "
        "fa7005f6fc495b78's start still found only buttons 0/0, 0/1, 0/3, 0/4 clickable: the state did not reach the "
        "title's flag reads (the cause - presumably the system data loaded after the logo - is not established)"
    ),
    "0x13a": "replay only: 66b7594e6fdace7a is run by the title's scene replay (8ba14d69f5ae208f mode 1); see 0x139",
    "0x13c": "gallery only: 803a0b6401936de5; see 0x139",
}


def judgements() -> dict[str, Any]:
    """The judgements as written into the census folder (judgements.json)."""
    return {"about": __doc__.strip().splitlines()[0], "files": FILES, "unobserved": UNOBSERVED, "commands": C}
