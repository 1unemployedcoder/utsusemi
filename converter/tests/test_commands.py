# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The command table and the coverage table (utsusemi.bgi.commands) on hand-built data: coverage reasons,
the merge of census, coverage, evidence and judgements, the Markdown renderings and their check."""

import json
from collections import Counter
from pathlib import Path

from utsusemi.bgi import commands
from utsusemi.common import JsonObject, jsonout

CENSUS: JsonObject = {
    "sysprg_sha256": "x",
    "commands": [
        {
            "token": "0x140",
            "name": "msg",
            "module": "msgmod",
            "count": 3,
            "files": 2,
            "table_args": 5,
            "result": 0,
            "params": [],
        },
        {
            "token": "0x2e0",
            "name": "grp2_2e0",
            "module": "scnmod1",
            "count": 1,
            "files": 1,
            "table_args": 2,
            "result": 1,
            "params": ["slot"],
        },
        {
            "token": "0x0e7",
            "name": "gflag",
            "module": "coremod",
            "count": 2,
            "files": 1,
            "table_args": 1,
            "result": 1,
            "params": [],
        },
    ],
}
# a synthetic handler program; a census file is named from it, never as a literal (G-DATA-2's census form)
PROG = "msgprog"
SITES = {
    0x140: [("a.arc/scene1", "scene1", 0x10), ("a.arc/scene1", "scene1", 0x20), ("a.arc/scene2", "scene2", 0x10)],
    0x2E0: [("b.arc/tool", "tool", 0x40)],
    0xE7: [("a.arc/scene2", "scene2", 0x30), ("a.arc/scene2", "scene2", 0x50)],
}
SCAN = commands.TraceScan(
    executed=Counter({("scene1", 0x10): 2, ("scene2", 0x10): 1}),
    entered=Counter({"scene1": 2, "scene2": 1}),
    traces=("run/trace.jsonl",),
)
NOTES: JsonObject = {"files": {"tool": "a developer tool"}, "unobserved": {"0x2e0": "debug only"}}


def test_coverage_reasons_and_totals() -> None:
    cov = commands.coverage_from(CENSUS, SITES, SCAN, NOTES)
    msg, tool, flag = jsonout.objs(cov["commands"])
    assert (msg["observed"], msg["sites_executed"], msg["sites"], msg["executions"]) == (True, 2, 3, 3)
    assert not tool["observed"] and tool["note"] == "debug only"
    assert tool["unobserved_sites"] == [
        {
            "site": "b.arc/tool:0x40",
            "reason": "not reached: its file was never entered by a traced run - a developer tool",
        }
    ]
    assert jsonout.text(jsonout.objs(flag["unobserved_sites"])[0]["reason"]).startswith("conditional:")
    t = jsonout.obj(cov["totals"])
    assert (t["game_commands"], t["game_commands_observed"], t["library_commands"], t["library_commands_observed"]) == (
        2,
        1,
        1,
        0,
    )
    assert (t["scenario_files"], t["scenario_files_entered"], t["files_not_entered"]) == (3, 2, ["tool"])
    md = commands.render_coverage(cov)
    assert "| 0x2e0 | grp2_2e0 | 1 | 0/1 | 0 | **no** | 0/1 |" in md and "`b.arc/tool:0x40`" in md


def test_command_table_merges_and_checks(tmp_path: Path) -> None:
    cov = commands.coverage_from(CENSUS, SITES, SCAN, NOTES)
    evi: JsonObject = {
        "traces": ["run/trace.jsonl"],
        "commands": [
            {
                "token": "0x140",
                "executions": 3,
                "executions_by_pace": {"skip": 3},
                "handler": {"program": f"programs/progs/{PROG}.bpsrc", "function": "sub_13c8", "line": 325},
                "args": [
                    {
                        "index": 1,
                        "strings": 3,
                        "distinct_strings": 3,
                        "string_samples": ["t"],
                        "numbers": {},
                        "distinct_numbers": 0,
                        "min": None,
                        "max": None,
                    }
                ],
                "sequences": [
                    {
                        "pace": "skip",
                        "executions": 3,
                        "distinct_sequences": 1,
                        "example": {
                            "trace": "run/trace.jsonl",
                            "line": 7,
                            "file": "scene1",
                            "off": "0x10",
                            "primitives": ["gfx0.text_out(1)"],
                        },
                    }
                ],
            }
        ],
    }
    jud: JsonObject = {
        "commands": {
            "0x140": {
                "meaning": "Show a message.",
                "category": "text",
                "staging": "waits",
                "psp": {"difficulty": "moderate", "technique": "atlas"},
                "status": "proven",
            },
            "0x2e0": {"meaning": "Read a position.", "category": "debug", "psp": {"difficulty": "not ported"}},
        }
    }
    cmds = commands.build_commands(CENSUS, cov, evi, jud)
    r = jsonout.objs(cmds["commands"])[0]
    assert (
        r["judged"]
        and r["observed"]
        and r["evidence_generated"]
        == [f"programs/progs/{PROG}.bpsrc:325 (sub_13c8)", "run/trace.jsonl:7 (skip, scene1:0x10)"]
    )
    totals = jsonout.obj(cmds["totals"])
    assert totals["judged"] == 2 and totals["by_category"] == {"?": 1, "debug": 1, "text": 1}
    md = commands.render_commands(cmds)
    assert "| 0x140 | msg | 3 | text | Show a message. | waits | moderate | yes (2/3) |" in md
    # the check: judgements.json the profile's rendering, renderings current, every census command judged
    assert commands.check(tmp_path)[0].startswith("judgements.json is not the rendering")
    commands.write_judgements(tmp_path)
    (tmp_path / "census.json").write_text(json.dumps(CENSUS))
    (tmp_path / "coverage.json").write_text(json.dumps(cov))
    (tmp_path / "coverage.md").write_text(commands.render_coverage(cov))
    (tmp_path / "commands.json").write_text(json.dumps(cmds))
    (tmp_path / "commands.md").write_text(md)
    assert commands.check(tmp_path) == ["0x0e7 gflag: not judged"]
    (tmp_path / "commands.md").write_text(md + "edited\n")
    assert any("commands.md is not the rendering" in b for b in commands.check(tmp_path))


def test_judgements_json_is_the_profile_rendering(tmp_path: Path) -> None:
    commands.write_judgements(tmp_path)
    assert not any(b.startswith("judgements.json") for b in commands.check(tmp_path))
    (tmp_path / "judgements.json").write_text(commands.judgements_text().replace("Show one message", "Show a message"))
    assert commands.check(tmp_path)[0].startswith("judgements.json is not the rendering")
