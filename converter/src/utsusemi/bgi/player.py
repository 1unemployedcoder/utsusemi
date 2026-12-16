# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work (the reference player runs as an external program only).
"""The reference player of Stage 1 and its scenario trace.

The player is upstream OpenBGI with this repository's four local patches of the GPL tool (the 1.647
engine profile, the 8-bit CompressedBG v2 fix, the JSON-lines command trace, the headless host's
choices), built by tools/build-openbgi-player.sh into .tools/openbgi-player/bin/: `openbgi` (a
window) and `openbgi-headless` (upstream's deterministic test host: no window, a clock of its own
that starts at 0 and moves only between frames, scripted input).

`play` runs the windowed player on a copy with --overlay and its data folder outside the
repository, so nothing is ever written into the copy.

`trace` drives the headless host through one scene and writes the command trace (patch 0003
describes the lines):

  1. title pass - the title menu's buttons are found with the host's --targets (the first
     button of the first menu is START);
  2. the game's pace: in auto mode (the default) the config word behind the message window's AUTO
     is written as on when the scene's first command is dispatched (the trace's state input; with
     `state_in`, whose state is written earlier, a first-message pass finds the scene's first `msg`
     and the run clicks AUTO 1 s after it instead); with `skip` the skip key (Ctrl) is
     held from just after START, which runs every message, wait and transition through at
     once (the game's own forced skip: unread text too) - commands run as they do in play,
     their waits do not;
  3. the trace - START, then AUTO or the skip key; the run stops when the scene is left
     (`--until-end`) or N frames after its first command (`--frames`). With `repeat` > 1 the
     same run is made again and the traces must agree in everything but the clock fields. With
     `background` the primitives of the other threads are lines of their own (with the command
     they ran during), not only counts. With `fold_check` the run is made once more unfolded
     (BGI_TRACE_JSONL_FOLD=0) and the engine's folding is compared with utsusemi.bgi.fold's.

Choices are answered (`choose`, the trace's BGI_TRACE_CHOOSE policy; the host clicks the button
the policy picks among those a click reaches - patch 0004): "new" by default, the lowest button
a choice command was not answered with before in the run, so that menus that loop end; each
answer is a "choice" line of the trace. A command of the scene open for STALL_MS (a choice the
policy cannot answer, a wait nobody ends) stops the run, and the scene counts as not finished.

A scene is entered the way a fresh game reaches it (`from_start`: the title's START runs the
game's own Main) or directly: a stub Main, compiled by OpenBGI from two lines, is laid over the
game with the engine's --patch and calls the scene, then quits. A scene entered directly runs
with the fresh game's flags, unless `state_from` names the states of a playthrough: the flags and
work words the scene was entered with there (global and local; BGI_TRACE_STATE_DIR) are written
into the machine when its first command is dispatched.

`playthrough` plays the game as a player does, through the real Main from the title, in runs:
each run is a fresh process from the title's START to Main's `quit` (the end of the chapter
picked; or a `quit` elsewhere, back to the title), in skip mode, answering the choices by its
own policy; it starts with the lasting state
(global flags and work: chapter unlocks, endings seen) the run before it ended with, as the
original keeps them across sessions. Each run writes its trace, the state each scenario file was
entered with (states/), the state it ended with, and a summary.

Everything a run writes (traces, logs, the engine's data folder, the stub, states) goes to the
output directory, which must lie outside the repository. One run at a time: the engine keeps
the original's single-instance lock, and a second instance leaves at once.
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import IO, Any, Literal, cast

from .. import common
from ..common import ConverterError, JsonObject, JsonValue, jsonout, name_hash
from . import assets, census, fold, openbgi, scenario
from .profiles.subahibi.judgements import LOGO_FILE

# The message window's AUTO button of the JP copy (1280 x 960), as the headless host's --targets
# lists it (the window's buttons, left to right: SAVE LOAD Q.SAVE Q.LOAD AUTO SKIP CONFIG HIDE).
AUTO_BUTTON = (814, 922)
AUTO_DELAY_MS = 1000  # after the first message began: the window and its buttons are up
# The message window's AUTO is the config word at global memory 32 + 4 (e3dd504bb9e48c4b:427 toggles it;
# a99abe5292620a89:209 hands it to text_set_auto_advance with every message): written as 1 when the scene
# starts, auto mode needs no click (a click at the first message misses when the scene opens with the
# player's input blocked - an unskippable first viewing).
AUTO_FLAG = (32 + 4, b"\x01\x00")
# The player's text speed: the config word at 32 + 10 (0c1564e2cb5ec77f:551-557), written with the scene's state; the
# game applies it at its next speed command ending an override (a99abe5292620a89:441-455; W3-R59, a slow-speed trace)
TEXT_SPEED_WORD = 32 + 10
SKIP_DELAY_MS = 600  # the skip key goes down this long after START's click
SKIP_REPRESS_MS = 1000  # and is pressed again this often (up for SKIP_UP_MS): a key held across the
SKIP_UP_MS = 40  # game's input flush ("80 16", e.g. at an unskippable first viewing) no longer counts
TITLE_SCAN_MS = 120000  # the title pass: targets every 500 ms up to here
STALL_MS = 600000  # a command of the scene open this long: nobody answers it - the run stops
# The game clock a scene may need in auto mode (ruling N-14: a fixed hour cut long scenes short), derived from the
# scene: twice the length of the voices its strings name plus the auto-mode delay of all its strings' bytes at the
# slowest setting, (4 - 0) x 22.5 ms per byte (docs/design/subsystems/script.md section 6), plus a floor.
AUTO_MS_PER_BYTE_MAX = 90
BUDGET_FLOOR_MS = 600000
WALL_TIMEOUT_MIN_S = 3600  # the host runs at least at real time: the wall-clock limit is the budget, at least this
CLOCK_KEYS = {"t", "f", "t0", "f0", "t1", "f1"}
DEFAULT_CHOOSE = "new"

# The game's state as its scenario commands address it (0e9dec63fbc73d2b): global flags, 256 bits at 160 (set_gflag
# sub_1c42: "160 + (n >> 3)"), and global work, 64 words at 192 (set_gwork sub_1ac4: "192 + n * 4") - the lasting state,
# kept across sessions (chapter unlocks, endings); local flags, 2048 bits at 0x15010 + 31664 (set_lflag sub_1b52), and
# local work, 256 words right after them at 0x15010 + 31920 (set_lwork sub_1a28) - one playthrough's.
GLOBAL_REGION = (160, 32 + 256)
LOCAL_REGION = (0x15010 + 31664, 256 + 1024)
QUIT_TOKEN = 0x0F4  # 0e9dec63fbc73d2b's quit: the end of Main, or of a chapter that returns to the title


class PlayerError(ConverterError):
    pass


Json = JsonObject  # a trace event or a summary: a JSON document at the trace's boundary


def player_tool(headless: bool = True) -> str:
    """The `common.run` name of the reference player: its headless host or its window."""
    return "openbgi-headless" if headless else "openbgi-player"


def find_player(headless: bool = True) -> Path:
    """The reference player's binary, checked against the pin (ToolMissingError / ToolVersionError)."""
    return common.resolve(player_tool(headless))


# ---- pure parts (synthetic tests) ----------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    t: int
    kind: str
    x: int  # where a click reaches it ("at"), -1 when covered
    y: int
    owner: str
    group: str
    flags: str


_TARGET = re.compile(r"^(\d+) (\w+) (-?\d+),(-?\d+) (\d+)x(\d+) at (-?\d+),(-?\d+) owner (\S+) (\S+)(.*)$")


def parse_targets(text: str) -> list[Target]:
    """The lines of the host's targets.txt: `<ms> <kind> <x>,<y> <w>x<h> at <x>,<y> owner <o> <g>/<i> ...`."""
    out = []
    for line in text.splitlines():
        m = _TARGET.match(line.strip())
        if m:
            out.append(
                Target(
                    int(m.group(1)),
                    m.group(2),
                    int(m.group(7)),
                    int(m.group(8)),
                    m.group(9),
                    m.group(10),
                    m.group(11).strip(),
                )
            )
    return out


def title_start(targets: list[Target], button: int = 0) -> tuple[int, int, int]:
    """(ms, x, y) of a title button (START: 0): button "0/<button>" of the first time any button can
    be clicked (START when `button` is 0 and it is missing: the first button then)."""
    buttons = [t for t in targets if t.kind == "button" and t.x >= 0 and "disabled" not in t.flags]
    if not buttons:
        raise PlayerError("no clickable button in the title pass: the title menu never came up")
    t0 = min(b.t for b in buttons)
    first = [b for b in buttons if b.t == t0 and b.group == f"0/{button}"]
    if not first and button == 0:
        first = [b for b in buttons if b.t == t0]
    if not first:
        raise PlayerError(
            f"title button 0/{button} cannot be clicked when the menu comes up "
            f"(clickable: {sorted(b.group for b in buttons if b.t == t0)})"
        )
    return t0, first[0].x, first[0].y


def input_script(
    start: tuple[int, int, int], auto: tuple[int, int, int] | None = None, skip: bool = False, until: int = 3600000
) -> str:
    """The host's input: START half a second after the menu came up; then AUTO when given, or
    the skip key (Ctrl) held up to `until`, let go of and pressed again every SKIP_REPRESS_MS (a
    key held across the game's input flush does not count until it is released: the engine's
    Input_CheckSkip, "80 16" / "80 17")."""
    click = start[0] + 500
    lines = [f"{click} click {start[1]} {start[2]}"]
    if auto:
        lines.append(f"{auto[0]} click {auto[1]} {auto[2]}")
    if skip:
        down = click + SKIP_DELAY_MS
        lines.append(f"{down} down CONTROL")
        lines.append(f"{down + SKIP_REPRESS_MS}-{until}/{SKIP_REPRESS_MS} up CONTROL")
        lines.append(f"{down + SKIP_REPRESS_MS + SKIP_UP_MS}-{until}/{SKIP_REPRESS_MS} down CONTROL")
    return "\n".join(lines) + "\n"


def stub_source(scene: str) -> str:
    """The stub Main of a direct entry: call the scene, then quit (base tokens 0xF0, 0xF4)."""
    if not re.fullmatch(r"[0-9A-Za-z_\-]+", scene):
        raise PlayerError(f"not a scenario file name: {scene!r}")
    return f'#style library\nmain() {{\n    call_scenario("{scene}");\n    quit();\n}}\n'


def state_name(scene: str) -> str:
    """The file name patch 0003's trace writer gives the state a scenario file was entered with (PF-7)."""
    return re.sub(r"[^0-9a-z_\-]", "_", scene.lower()) + ".state"


def parse_state(text: str) -> dict[int, bytes]:
    """A state file ("OFF HEX" lines, as BGI_TRACE_STATE_OUT writes them): offset -> bytes."""
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[int(parts[0], 0)] = bytes.fromhex(parts[1])
    return out


def format_state(regions: dict[int, bytes]) -> str:
    return "".join(f"{off} {data.hex()}\n" for off, data in sorted(regions.items()))


def lasting(regions: dict[int, bytes]) -> dict[int, bytes]:
    """The part of a state the original keeps across sessions: the global flags and work."""
    off, n = GLOBAL_REGION
    return {o: d for o, d in regions.items() if o == off and len(d) == n}


def flags_set(regions: dict[int, bytes], base: int, count: int, off: int) -> list[int]:
    """The numbers of the flags set in a bit field of `count` flags at `base`, from a state."""
    data = regions.get(off)
    if data is None or base < off or base + (count + 7) // 8 > off + len(data):
        return []
    return [i for i in range(count) if data[base - off + (i >> 3)] >> (i & 7) & 1]


def global_flags(regions: dict[int, bytes]) -> list[int]:
    return flags_set(regions, GLOBAL_REGION[0], 256, GLOBAL_REGION[0])


def global_work(regions: dict[int, bytes]) -> dict[int, int]:
    data = regions.get(GLOBAL_REGION[0])
    if data is None:
        return {}
    w = data[32:]
    vals = {i: int.from_bytes(w[i * 4 : i * 4 + 4], "little", signed=True) for i in range(len(w) // 4)}
    return {i: v for i, v in vals.items() if v}


def choose_rules(policy: str) -> list[str]:
    """The rules of a BGI_TRACE_CHOOSE policy, checked as the engine reads them (patch 0003's trace writer, PF-7)."""
    value = r"(first|last|new|rnew|\d+)"
    rules = [r for r in policy.split(";") if r]
    for r in rules:
        if not (
            re.fullmatch(value, r)
            or re.fullmatch(rf"list:{value}(,{value})*", r)
            or re.fullmatch(rf"[0-9A-Za-z_\-]+@0x[0-9a-fA-F]+={value}(,{value})*", r)
        ):
            raise PlayerError(
                f"choice rule not understood: {r!r} (first|last|new|rnew|N, list:V,..., FILE@0xOFF=V,...)"
            )
    return rules


def read_trace(path: Path) -> list[Json]:
    with Path(path).open(encoding="utf-8") as f:
        return [cast(Json, json.loads(line)) for line in f if line.strip()]


def without_clock(ev: Any) -> Any:
    """An event with the clock fields (t, f, t0, f0, t1, f1) taken out, at every depth."""
    if isinstance(ev, dict):
        return {k: without_clock(v) for k, v in ev.items() if k not in CLOCK_KEYS}
    if isinstance(ev, list):
        return [without_clock(v) for v in ev]
    return ev


def compare_traces(a: list[Json], b: list[Json]) -> Json:
    """Equal but for the clock? Else the first differing line (1-based)."""
    na, nb = [without_clock(e) for e in a], [without_clock(e) for e in b]
    for i, (x, y) in enumerate(zip(na, nb, strict=False)):  # (lengths compared below)
        if x != y:
            return {"equal": False, "first_difference_line": i + 1, "lines": [len(a), len(b)]}
    return {
        "equal": len(na) == len(nb),
        "first_difference_line": None if len(na) == len(nb) else min(len(na), len(nb)) + 1,
        "lines": [len(a), len(b)],
    }


def scene_commands(events: list[Json], scene: str) -> list[Json]:
    return [e for e in events if e.get("ev") == "cmd" and str(e.get("file") or "").lower() == scene.lower()]


def coverage(events: list[Json], scene: str, f: scenario.ScnFile, table: dict[int, openbgi.Command]) -> Json:
    """The scene's commands in the trace against the file: every traced offset must hold the token
    traced; the static command sites (the census simulation) executed and not; the argument count
    each command popped against the simulation's."""
    cmds = scene_commands(events, scene)
    tok_at = {t.offset: t.token for t in f.tokens}
    sites = {s.offset: s for s in census.simulate(f, table, scene).sites}
    offs = [_hex(c["off"]) for c in cmds]
    wrong_token: list[JsonValue] = [c["off"] for c in cmds if tok_at.get(_hex(c["off"])) != _hex(c["token"])]
    argc_diff: list[JsonValue] = [
        c["off"] for c in cmds if _hex(c["off"]) in sites and c["argc"] != sites[_hex(c["off"])].argc
    ]
    not_executed = sorted(set(sites) - set(offs))
    return {
        "commands_executed": len(cmds),
        "distinct_offsets": len(set(offs)),
        "static_command_sites": len(sites),
        "sites_executed": len(set(sites) & set(offs)),
        "sites_not_executed": list[JsonValue](f"0x{o:x}" for o in not_executed),
        "executed_offsets_not_sites": list[JsonValue](f"0x{o:x}" for o in sorted(set(offs) - set(sites))),
        "offsets_with_another_token": wrong_token,
        "argc_unlike_simulation": argc_diff,
        "unterminated": sum(1 for c in cmds if c.get("unterminated")),
    }


def _hex(v: JsonValue) -> int:
    """A trace's hex field ("0x1a4") as a number."""
    return int(jsonout.text(v), 16)


def entered_files(events: list[Json]) -> list[Json]:
    """The scenario files a trace's commands came from, in the order first entered, with counts."""
    first: dict[str, tuple[JsonValue, JsonValue]] = {}
    count: dict[str, int] = {}
    for e in events:
        if e.get("ev") == "cmd" and e.get("file"):
            k = jsonout.text(e["file"]).lower()
            first.setdefault(k, (e["file"], e["seq"]))
            count[k] = count.get(k, 0) + 1
    return [{"file": f, "first_seq": seq, "commands": count[k]} for k, (f, seq) in first.items()]


def choices(events: list[Json]) -> list[Json]:
    return [
        {
            k: e[k]
            for k in (
                "seq",
                "file",
                "off",
                "token",
                "ordinal",
                "visit",
                "buttons",
                "rule",
                "want",
                "chosen",
                "unavailable",
            )
            if k in e
        }
        for e in events
        if e.get("ev") == "choice" and "retry" not in e
    ]


def scene_budget_ms(f: scenario.ScnFile, voice_ms: Mapping[str, int]) -> int:
    """A bound on the game clock the scene needs in auto mode (see AUTO_MS_PER_BYTE_MAX): `voice_ms` maps a voice
    entry's name (lower case) to its length; every string of the file counts, a voice name by its length."""
    strings = [s for s in (f.string_at(t.operands[0]) for t in f.tokens if t.token == scenario.STR) if s]
    voices = sum(voice_ms.get(s.lower(), 0) for s in strings)
    text_bytes = sum(len(s.encode("cp932", "replace")) for s in strings)
    return 2 * (voices + AUTO_MS_PER_BYTE_MAX * text_bytes) + BUDGET_FLOOR_MS


def voice_lengths(entries_csv: Path) -> dict[str, int]:
    """Voice entry name (lower case) -> length in ms, from a copy's inventory (`entries.csv`)."""
    out: dict[str, int] = {}
    with Path(entries_csv).open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("category") == "voice" and row.get("duration_s"):
                out.setdefault(row["name"].lower(), round(float(row["duration_s"]) * 1000))
    return out


# ---- runs ----------------------------------------------------------------------------------------


def _scenario_files(game: Path) -> dict[str, scenario.ScnFile]:
    """The copy's scenario files by name (lower case): the entries the engine loads (census.scenario_entries,
    the measured rule of `assets`); two loaded files of one name in different lookup groups are refused."""
    out: dict[str, scenario.ScnFile] = {}
    for arc, name, payload in census.scenario_entries(game):
        if name.lower() in out:
            raise PlayerError(f"two loaded scenario files named {name!r} (the second in {arc.name})")
        out[name.lower()] = scenario.parse(payload)
    return out


def engine_args(game: Path, patch: Path | None) -> list[str]:
    return ["--", "--overlay", *([f"--patch={patch}"] if patch else []), str(game)]


def run_host(
    binary: Path, host_args: list[str], engine_args: list[str], env: dict[str, str], log: Path, timeout: int
) -> None:
    with log.open("w", encoding="utf-8") as f:
        p = common.run(
            "openbgi-headless", [*host_args, *engine_args], executable=binary, env=env, output=f, timeout=timeout
        )
    if p.returncode != 0:
        raise PlayerError(f"the headless host failed ({p.returncode}), see {log}")
    if "the run ended after 0 ms" in log.read_text(encoding="utf-8", errors="replace"):
        # the engine's single-instance lock ("OpenBGI Lock", the original's mutex): a second
        # instance hands over to the first and leaves at once
        raise PlayerError(f"the engine ended at once - is another OpenBGI instance running (one at a time)? see {log}")


def engine_env(work: Path, game: Path, extra: Mapping[str, object]) -> dict[str, str]:
    data = work / "data"
    if data.exists():
        shutil.rmtree(data)  # a fresh engine data folder per pass: the same start every time
    data.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("BGI_")}
    env.update(
        {
            "BGI_DATA": str(data),
            "BGI_GAMES": str(data / "openbgi.json"),
            "BGI_MSGBOX_STDERR": "1",
            "BGI_TRACE_SYSPRG": str(assets.system_programs(game)),
        }
    )
    env.update({k: str(v) for k, v in extra.items() if v is not None})
    return env


def _regions(*rs: tuple[int, int]) -> str:
    return ",".join(f"{o}:{n}" for o, n in rs)


def _title(
    host: Path,
    eng: list[str],
    work: Path,
    game: Path,
    timeout: int,
    button: int = 0,
    env: Mapping[str, object] | None = None,
) -> tuple[int, int, int]:
    """1. the title menu: where a button (START: 0) is and when it can be clicked."""
    (work / "title-input.txt").write_text(f"1000-{TITLE_SCAN_MS}/500 targets\n", encoding="utf-8")
    shots = work / "title"
    if shots.exists():
        shutil.rmtree(shots)
    shots.mkdir()  # (the host does not make it)
    run_host(
        host,
        [f"--run={TITLE_SCAN_MS}", "--every=0", "--targets", f"--shots={shots}", f"--input={work / 'title-input.txt'}"],
        eng,
        engine_env(work, game, env or {}),
        work / "title.log",
        timeout,
    )
    return title_start(parse_targets((shots / "targets.txt").read_text(encoding="utf-8")), button)


def _stub(tools: Path, game: Path, work: Path, scene: str) -> Path:
    patch = work / "stub"
    if patch.exists():
        shutil.rmtree(patch)
    patch.mkdir()
    (work / "stub.bsc").write_text(stub_source(scene), encoding="utf-8")
    p = openbgi.run(
        tools, ["scn", "-c", "-s", str(assets.system_programs(game)), str(work / "stub.bsc"), "-o", str(patch / "Main")]
    )
    if p.returncode != 0:
        raise PlayerError(f"the stub Main does not compile: {p.stderr.strip()[:300]}")
    return patch


@dataclass(frozen=True)
class TraceOptions:
    """How `trace_scene` runs a scene (the `trace` command's options)."""

    frames: int | None = None
    from_start: bool = False
    max_ms: int | None = None  # None: until the scene ends, within scene_budget_ms (needs `inventory`)
    repeat: int = 1
    timeout: int | None = None  # wall-clock seconds; None: the budget's length, at least WALL_TIMEOUT_MIN_S
    background: bool = False
    skip: bool = False
    choose: str | None = DEFAULT_CHOOSE
    state_from: Path | None = None
    fold_check: bool = False
    title_button: int = 0
    state_in: Path | None = None
    state_at: str = LOGO_FILE  # a scenario file's name, or the hash of its name (common.name_hash)
    inventory: Path | None = None  # the copy's entries.csv (voice lengths) for the default budget
    text_speed: int | None = None  # the player's text speed config word (None: the game's own, the fresh 4)


def _state_env(work: Path, scene: str, o: TraceOptions) -> dict[str, Path | str]:
    """The state the scene starts with: a playthrough's state at the scene, a run's lasting state, and
    in auto mode AUTO's config word."""
    state_env: dict[str, Path | str] = {}
    if o.state_from:
        st = Path(o.state_from) / state_name(scene)
        if not st.is_file():
            raise PlayerError(f"no state the scene was entered with: {st} (a playthrough's states/ folder)")
        shutil.copyfile(st, work / "state-in.txt")
        state_env = {"BGI_TRACE_STATE_IN": work / "state-in.txt", "BGI_TRACE_STATE_AT": scene}
    elif o.state_in:
        # a playthrough run's lasting state, written when `state_at` starts (LOGO_FILE: before the title's menu)
        (work / "state-in.txt").write_text(
            format_state(lasting(parse_state(Path(o.state_in).read_text(encoding="utf-8")))), encoding="utf-8"
        )
        state_env = {"BGI_TRACE_STATE_IN": work / "state-in.txt", "BGI_TRACE_STATE_AT": o.state_at}

    if not o.skip and not o.state_in:
        # auto mode: AUTO's config word, written with the scene's state when it starts (and the text speed's)
        st = work / "state-in.txt"
        regions = parse_state(st.read_text(encoding="utf-8")) if o.state_from else {}
        regions[AUTO_FLAG[0]] = AUTO_FLAG[1]
        if o.text_speed is not None:
            regions[TEXT_SPEED_WORD] = o.text_speed.to_bytes(2, "little")
        st.write_text(format_state(regions), encoding="utf-8")
        state_env = {"BGI_TRACE_STATE_IN": st, "BGI_TRACE_STATE_AT": scene}
    elif o.text_speed is not None:
        raise PlayerError("a text speed is written with the scene's state in auto mode only")
    return state_env


def _trace_summary(
    scene: str,
    o: TraceOptions,
    script: str,
    stop_rule: str,
    traces: list[list[Json]],
    context: tuple[scenario.ScnFile, dict[int, openbgi.Command]],
) -> Json:
    f, table = context
    ev = traces[0]
    stop = next((e for e in ev if e["ev"] == "stop"), None)
    cmds = scene_commands(ev, scene)
    stop_value: JsonValue = stop
    return {
        "scene": scene,
        "entry": f"title button 0/{o.title_button}"
        if o.title_button
        else "title START, the game's own Main"
        if o.from_start
        else "title START, a stub Main calling the scene",
        "pace": "skip (Ctrl held)"
        if o.skip
        else "auto (AUTO clicked)"
        if o.state_in
        else "auto (AUTO's config word set)",
        "choose": o.choose or None,
        "text_speed": o.text_speed,
        "state": f"entered with {o.state_from / state_name(scene)}"
        if o.state_from
        else f"the lasting state of {o.state_in}, written when {o.state_at} starts"
        if o.state_in
        else "the fresh game's",
        "input": list[JsonValue](script.strip().splitlines()),
        "stop_rule": stop_rule,
        "other_threads": "lines" if o.background else "counted per command",
        "stop": stop_value,
        # finished: left (or the frames ran out), or ended by the scene's own quit (back to the title)
        "finished": (stop is not None and stop["reason"] in ("leave", "frames"))
        or (not stop and bool(cmds) and _hex(cmds[-1]["token"]) == QUIT_TOKEN),
        "scene_t0": cmds[0]["t0"] if cmds else None,
        "scene_t1": cmds[-1]["t1"] if cmds else None,
        "trace_events": len(ev),
        "commands_total": sum(1 for e in ev if e["ev"] == "cmd"),
        "choices": list[JsonValue](choices(ev)),
        "coverage": coverage(ev, scene, f, table),
        "repeats": list[JsonValue](compare_traces(ev, other) for other in traces[1:]),
    }


def budget(o: TraceOptions, f: scenario.ScnFile) -> TraceOptions:
    """The options with the game-clock budget and the wall-clock limit filled in (an explicit value is kept)."""
    max_ms = o.max_ms
    if max_ms is None:
        if o.inventory is None:
            raise PlayerError("no budget: give max_ms or the copy's inventory (entries.csv) to derive it")
        max_ms = scene_budget_ms(f, voice_lengths(o.inventory))
    timeout = o.timeout if o.timeout is not None else max(WALL_TIMEOUT_MIN_S, max_ms // 1000)
    return replace(o, max_ms=max_ms, timeout=timeout)


def trace_scene(game: Path, scene: str, out: Path, opts: TraceOptions | None = None) -> Json:
    game, out = Path(game), Path(out)
    work = out / scene
    work.mkdir(parents=True, exist_ok=True)
    host = find_player(True)
    tools = openbgi.find_binary(None)
    _, table = openbgi.scan(tools, assets.system_programs(game))
    msg = next((c.token for c in table.values() if c.name == "msg"), None)
    files = _scenario_files(game)
    if scene.lower() not in files:
        raise PlayerError(f"no scenario file of name hash {name_hash(scene)} in {game}")
    o = budget(opts or TraceOptions(), files[scene.lower()])
    o = replace(o, state_at=next((n for n in files if name_hash(n) == o.state_at), o.state_at))  # a hash: the name
    assert o.max_ms is not None and o.timeout is not None  # (filled by budget)
    if o.choose:
        choose_rules(o.choose)
    state_env = _state_env(work, scene, o)

    patch = None if (o.from_start or o.title_button) else _stub(tools, game, work, scene)
    eng = engine_args(game, patch)
    start = _title(host, eng, work, game, o.timeout, o.title_button, state_env if o.state_in else None)

    # 2. auto mode with a state written before the scene: up to its first message, where AUTO is clicked
    auto = None
    if msg is not None and not o.skip and o.state_in:
        (work / "first-input.txt").write_text(input_script(start), encoding="utf-8")
        env = engine_env(
            work,
            game,
            {
                "BGI_TRACE_JSONL": work / "first.jsonl",
                "BGI_TRACE_JSONL_SCENE": scene,
                "BGI_TRACE_JSONL_STOP": f"0x{msg:x}",
                "BGI_TRACE_CHOOSE": o.choose or None,
                **state_env,
            },
        )
        run_host(
            host,
            [f"--run={o.max_ms}", "--every=0", f"--input={work / 'first-input.txt'}"],
            eng,
            env,
            work / "first.log",
            o.timeout,
        )
        stop = next((e for e in read_trace(work / "first.jsonl") if e["ev"] == "stop"), None)
        if stop:
            auto = (jsonout.integer(stop["t"]) + AUTO_DELAY_MS, *AUTO_BUTTON)

    # 3. the trace (and its repeats, and the unfolded run of the fold check)
    script = input_script(start, auto, o.skip, until=o.max_ms)
    (work / "input.txt").write_text(script, encoding="utf-8")
    stop_rule = f"frames:{o.frames}" if o.frames else "leave"
    runs = [("trace.jsonl", "1")] + [(f"trace-{k + 1}.jsonl", "1") for k in range(1, max(1, o.repeat))]
    if o.fold_check:
        runs.append(("trace-unfolded.jsonl", "0"))
    traces = []
    for name, fold_on in runs:
        env = engine_env(
            work,
            game,
            {
                "BGI_TRACE_JSONL": work / name,
                "BGI_TRACE_JSONL_SCENE": scene,
                "BGI_TRACE_JSONL_STOP": stop_rule,
                "BGI_TRACE_JSONL_STALL": STALL_MS,
                "BGI_TRACE_JSONL_BG": "1" if o.background else "0",
                "BGI_TRACE_JSONL_FOLD": fold_on,
                "BGI_TRACE_CHOOSE": o.choose or None,
                **state_env,
            },
        )
        run_host(
            host,
            [f"--run={o.max_ms}", "--every=0", f"--input={work / 'input.txt'}"],
            eng,
            env,
            work / name.replace(".jsonl", ".log"),
            o.timeout,
        )
        if fold_on == "1":
            traces.append(read_trace(work / name))  # (the unfolded one is streamed by the check)
    shutil.rmtree(work / "data", ignore_errors=True)

    summary = _trace_summary(scene, o, script, stop_rule, traces, (files[scene.lower()], table))
    if o.fold_check:
        unfolded = work / "trace-unfolded.jsonl"
        fc = fold.check_fold(fold.read_events(unfolded), traces[0])
        fc["bytes"] = {
            "unfolded": unfolded.stat().st_size,
            "folded": (work / "trace.jsonl").stat().st_size,
        }
        summary["fold_check"] = fc
        unfolded.unlink()  # (the check is the result; the file is large)
    (work / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def playthrough(
    game: Path,
    out: Path,
    runs: list[tuple[str, str]],
    state_in: Path | None = None,
    max_ms: int = 4 * 3600000,
    timeout: int = 3 * 3600,
    background: bool = False,
) -> list[Json]:
    """The runs in turn, each from the title through the game's Main with the lasting state the
    one before ended with (the first: `state_in`'s, or the fresh game's)."""
    game, out = Path(game), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    host = find_player(True)
    tools = openbgi.find_binary(None)
    _, table = openbgi.scan(tools, assets.system_programs(game))
    files = _scenario_files(game)
    for _, policy in runs:
        choose_rules(policy)
    eng = engine_args(game, None)
    carried = lasting(parse_state(Path(state_in).read_text(encoding="utf-8"))) if state_in else None
    results = []
    for name, policy in runs:
        if not re.fullmatch(r"[0-9A-Za-z_\-]+", name):
            raise PlayerError(f"not a run name: {name!r}")
        work = out / name
        work.mkdir(parents=True, exist_ok=True)
        states = work / "states"
        if states.exists():
            shutil.rmtree(states)
        states.mkdir()
        start = _title(host, eng, work, game, timeout)
        script = input_script(start, skip=True, until=max_ms)
        (work / "input.txt").write_text(script, encoding="utf-8")
        env = {
            "BGI_TRACE_JSONL": work / "trace.jsonl",
            "BGI_TRACE_JSONL_SCENE": "main",
            "BGI_TRACE_JSONL_STOP": f"any:0x{QUIT_TOKEN:x}",
            "BGI_TRACE_JSONL_STALL": STALL_MS,
            "BGI_TRACE_JSONL_BG": "1" if background else "0",
            "BGI_TRACE_CHOOSE": policy,
            "BGI_TRACE_STATE_REGIONS": _regions(GLOBAL_REGION, LOCAL_REGION),
            "BGI_TRACE_STATE_OUT": work / "state.txt",
            "BGI_TRACE_STATE_DIR": states,
        }
        if carried:
            (work / "state-in.txt").write_text(format_state(carried), encoding="utf-8")
            env.update({"BGI_TRACE_STATE_IN": work / "state-in.txt", "BGI_TRACE_STATE_AT": "main"})
        elif (work / "state-in.txt").exists():
            (work / "state-in.txt").unlink()
        run_host(
            host,
            [f"--run={max_ms}", "--every=0", f"--input={work / 'input.txt'}"],
            eng,
            engine_env(work, game, env),
            work / "trace.log",
            timeout,
        )
        shutil.rmtree(work / "data", ignore_errors=True)
        ev = read_trace(work / "trace.jsonl")
        stop = next((e for e in ev if e["ev"] == "stop"), None)
        end = parse_state((work / "state.txt").read_text(encoding="utf-8")) if (work / "state.txt").is_file() else {}
        entered = entered_files(ev)
        cov: Json = {}
        for e in entered:
            file = jsonout.text(e["file"])
            f = files.get(file.lower())
            if f is not None:
                c = coverage(ev, file, f, table)
                cov[file] = {k: c[k] for k in ("sites_executed", "static_command_sites")} | {
                    "problems": len(jsonout.items(c["offsets_with_another_token"]))
                    + len(jsonout.items(c["argc_unlike_simulation"]))
                }
        before = carried or {}
        stop_value: JsonValue = stop
        summary: Json = {
            "run": name,
            "choose": policy,
            "input": list[JsonValue](script.strip().splitlines()),
            "state_in": "the fresh game's" if not carried else "the lasting state the run before ended with",
            "global_flags_in": list[JsonValue](global_flags(before)),
            "global_flags_out": list[JsonValue](global_flags(end)),
            "global_work_out": {str(k): v for k, v in global_work(end).items()},
            "stop": stop_value,
            "finished": stop is not None and stop["reason"] == "token",
            "commands_total": sum(1 for e in ev if e["ev"] == "cmd"),
            "game_ms": ev[-1].get("t") if ev else None,
            "entered": list[JsonValue](entered),
            "choices": list[JsonValue](choices(ev)),
            "coverage": cov,
        }
        (work / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        results.append(summary)
        carried = lasting(end) or carried
    return results


def play(game: Path, data: Path, extra: list[str], output: IO[str] | Literal["inherit"] = "inherit") -> int:
    """The windowed player on a copy: --overlay, the engine's data folder at `data`; its own output to
    the terminal, or to `output` (the command line's --json keeps stdout for its document)."""
    binary = find_player(False)
    data.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({"BGI_DATA": str(data), "BGI_GAMES": str(data / "openbgi.json")})
    return common.run(
        player_tool(False), ["--overlay", *extra, str(game)], executable=binary, env=env, output=output
    ).returncode
