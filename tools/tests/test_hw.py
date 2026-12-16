# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/slice.py hw's reading of the frame-counter build's channel (slicekit.hw) on synthetic rows: every row kind
parsed and a malformed row counted; the op rows against the timeline as they arrive (an equal trace; a name off ends
the comparison at its index, said at once; a press later than the oracle's moves every later op, which the
re-anchored count takes back, while a time the PSP changed itself stays counted); the frames summed up (missed vblanks,
held frames, the fence's waits, the misses the GE's and the CPU's, their lines, a miss right after the channel's own
write); the save requests by their rows (the safe point's saves of the system record: their frames, the misses at and
after each start, the time other threads took from main meanwhile); the pad script of the opening and its choices'
answer; a file followed while another thread writes it; and the frame flags equal to us_test_hwlink.h's."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

from utsusemi.gen import params as gp

from slicekit import hostrun as hr
from slicekit import hw

POOL = gp.BUDGET_POOL_BLOCKS  # the planned pool the build reports (ruling LR-301)

ROOT = Path(__file__).resolve().parents[2]
UNITS = {3: "00000000000000aa", 4: "00000000000000bb"}


def steps() -> list[dict[str, Any]]:
    return [
        {"u": "00000000000000aa", "src": 16, "op": "BG_SET", "us": 0, "end": 0},
        {"u": "00000000000000aa", "src": 20, "op": "CHOICE", "us": 0, "end": 100000},
        {"u": "00000000000000aa", "src": 32, "op": "CALL", "us": 100000, "end": 100000},
        {"u": "00000000000000bb", "src": 8, "op": "MSG", "us": 100000, "end": 500000},
        {"u": "00000000000000aa", "src": 40, "op": "WAIT", "us": 500000, "end": 900000},
    ]


def run_ops(shift: int = 0, own: int = 0) -> list[hw.Op]:
    """The runtime's ops: equal to the timeline, the choice taken `shift` us late, the WAIT `own` us longer."""
    return [
        (3, 0, "BG_SET", 0, 0),
        (3, 4, "CHOICE", 0, 100000 + shift),
        (3, 9, "CALL", 100000 + shift, 100000 + shift),
        (4, 0, "MSG", 100000 + shift, 500000 + shift),
        (3, 12, "WAIT", 500000 + shift, 900000 + shift + own),
    ]


def fed(ops: list[hw.Op]) -> tuple[hw.Stream, list[str]]:
    s = hw.Stream(steps(), UNITS)
    said = [x for x in (s.feed(op) for op in ops) if x]
    return s, said


def test_every_row_kind_is_parsed_and_a_bad_row_counted() -> None:
    t = hw.parse(
        [
            "utsusemi-hwlink/1",
            "frame 7 1 16683 42 3 1234 0 0 0 274 0 120 5",
            "op 3 1234 MSG 1000 2500",
            "press 5 16 2",
            "io 60 4096 812",
            "dump 120",
            "stop US_E_IO_READ engine/src/io/io.c:88",
            "end 900",
            "system 31 1",
            "save 40 2 1",
            "frame 8 1",
            "op 3 x MSG 1 2",
            "save 41 3 1",
            "draw 9 120 9000 30 40 50",
            "draw 9 120",
        ]
    )
    assert t.format_ok and t.frames[0] == hw.Frame(7, 1, 16683, 42, 3, 1234, 0, 0, 0, 274, 0, 120, 5)
    assert t.ops == [(3, 1234, "MSG", 1000, 2500)] and t.presses == [(5, 16, 2)] and t.ios == [(60, 4096, 812)]
    assert t.dumps == [120] and t.stops == ["US_E_IO_READ engine/src/io/io.c:88"] and t.end == 900 and t.bad == 4
    assert t.draws == [(9, 120, 9000, 30, 40, 50)], "a heavy draw's parts (lane CPUFRAME); a short draw row is bad"
    assert t.saves == [(40, 2, 1)], "a save row of a kind the channel does not write is malformed"
    assert t.system == 1 and hw.start(t) == "the card's system record"
    assert hw.start(hw.parse(["system 2 0"])) == "first boot" and hw.start(hw.parse([])) == "unknown"


def test_an_equal_trace_compares_equal() -> None:
    s, said = fed(run_ops())
    r = s.result()
    assert r["equal"] and r["reanchored_equal"] and r["compared"] == 4 and r["player_ops"] == 1 and not said
    assert r["equal_share"] == 1.0 and r["shifts"] == 0 and r["divergences"] == 0


def test_a_name_off_is_said_at_once_and_the_comparison_resyncs_past_it() -> None:
    ops = run_ops()
    ops[3] = (4, 0, "SE_PLAY", 100000, 500000)
    s, said = fed(ops)
    r = s.result()
    div = {
        "index": 2,
        "runtime_index": 2,
        "timeline": ["MSG"],
        "runtime": ["SE_PLAY"],
        "site": "00000000000000bb:0x8",
    }
    assert r["first_divergence"] == div and r["divergence_list"] == [div] and r["divergences"] == 1
    assert said == ["diverged at op 2: runtime SE_PLAY, timeline MSG at 00000000000000bb:0x8 (compared on past it)"]
    assert not r["equal"] and r["compared"] == 3 and r["equal_ops"] == 3 and r["equal_share"] == 0.75


def test_a_missing_op_resyncs_and_the_shift_it_makes_is_taken_back() -> None:
    """The PSP skips an op of 33 360 us (another branch): one divergence at its site, every later op paired and
    compared; the later ops' shift is listed once, as the divergence's, and the re-anchored comparison is equal past
    it, while the absolute times count every later op."""
    want = steps()
    want.insert(3, {"u": "00000000000000aa", "src": 36, "op": "PAUSE", "us": 100000, "end": 133360})
    for w in want[4:]:
        w["us"], w["end"] = w["us"] + 33360, w["end"] + 33360
    s = hw.Stream(want, UNITS)
    for op in run_ops():
        s.feed(op)
    r = s.result()
    assert r["divergence_list"] == [
        {"index": 2, "runtime_index": 2, "timeline": ["PAUSE"], "runtime": [], "site": "00000000000000aa:0x24"}
    ]
    assert r["compared"] == 4 and r["equal_ops"] == 2 and r["time_differences"]["MSG"]["ops"] == 1
    assert r["shift_list"] == [
        {
            "index": 3,
            "site": "00000000000000bb:0x8",
            "op": "MSG",
            "offset_us": -33360,
            "by_us": -33360,
            "after": "divergence",
        }
    ]
    assert r["shifts"] == 1 and r["own_shifts"] == 0 and r["reanchored_differences"] == {}
    assert r["reanchored_equal_ops"] == 4 and not r["reanchored_equal"]  # a divergence is never equal


def test_the_host_runs_words_tell_two_ops_of_one_name_apart() -> None:
    """The PSP skips the second of two MODEs side by side (another branch, the r42 run's ed822e3a5fba0497:0xc0): by
    name the longest common run pairs the first MODE with the second and blames the first; with the host run's words
    (the same package's T-HOSTRUN, one to one with the steps) the skipped op is the one named."""
    want = [
        {"u": "00000000000000aa", "src": 16, "op": "BG_SET", "us": 0, "end": 0},
        {"u": "00000000000000aa", "src": 20, "op": "MODE", "us": 0, "end": 0},
        {"u": "00000000000000aa", "src": 24, "op": "MODE", "us": 0, "end": 16680},
        {"u": "00000000000000aa", "src": 40, "op": "WAIT", "us": 16680, "end": 416680},
        {"u": "00000000000000aa", "src": 48, "op": "SE_PLAY", "us": 416680, "end": 416680},
    ]
    host: list[hw.Op] = [(3, 0, "BG_SET", 0, 0), (3, 4, "MODE", 0, 0), (3, 8, "MODE", 0, 16680)]
    host += [(3, 12, "WAIT", 16680, 416680), (3, 15, "SE_PLAY", 416680, 416680)]
    got: list[hw.Op] = [(3, 0, "BG_SET", 0, 0), (3, 4, "MODE", 0, 0), (3, 12, "WAIT", 0, 400000)]
    got += [(3, 15, "SE_PLAY", 400000, 400000)]
    by_name = hw.compare(got, want, UNITS)
    by_word = hw.compare(got, want, UNITS, host)
    assert by_name["aligned_by"] == "name" and by_name["first_divergence"]["site"] == "00000000000000aa:0x14"
    assert by_word["aligned_by"] == "word" and by_word["first_divergence"]["site"] == "00000000000000aa:0x18"
    assert by_word["shift_list"][0]["after"] == "divergence" and by_word["own_shifts"] == 0
    assert hw.compare(got, want, UNITS, host[:4])["aligned_by"] == "name"  # a host run that does not pair: by name


def test_a_shift_the_psp_made_itself_is_listed_once_with_its_site() -> None:
    """A frame yield the timeline lacks before the WAIT (a seen flag the card's record set, lane HWRUN3): one own shift
    at the WAIT's site, however many ops follow it; a shift right after the player's op is the player's."""
    ops = [o if k < 4 else (o[0], o[1], o[2], o[3] + 16680, o[4] + 16680) for k, o in enumerate(run_ops())]
    r = fed(ops)[0].result()
    assert r["shift_list"] == [
        {"index": 3, "site": "00000000000000aa:0x28", "op": "WAIT", "offset_us": 16680, "by_us": 16680, "after": ""}
    ]
    assert r["own_shifts"] == 1 and r["divergences"] == 0 and r["reanchored_differences"]["WAIT"]["ops"] == 1
    late = fed(run_ops(shift=33366))[0].result()
    assert late["shifts"] == 1 and late["own_shifts"] == 0 and late["shift_list"][0]["after"] == "player"


def test_a_late_press_is_taken_back_by_the_reanchoring() -> None:
    r = fed(run_ops(shift=33366))[0].result()
    assert not r["equal"] and r["time_differences"]["MSG"]["ops"] == 1
    assert r["reanchored_equal"] and r["reanchored_differences"] == {}


def test_a_time_the_psp_changed_itself_stays_counted() -> None:
    r = fed(run_ops(shift=33366, own=16683))[0].result()
    assert not r["reanchored_equal"]
    assert r["reanchored_differences"] == {
        "WAIT": {
            "ops": 1,
            "worst_us": 16683,
            "first": {"index": 3, "site": "00000000000000aa:0x28", "start_us": 0, "end_us": 16683},
        }
    }


def test_the_frames_are_summed_up() -> None:
    """Lane HWRUN2: the fence flag says the CPU waited for the GE at the frame's end (the GE the longer side), not that
    the GE was late (98 % of the r38 run's frames had it); a frame whose fence returned past the vblank was the GE's
    when the fence waited, the CPU's when it found the list already done; the lines from the hand-over to the fence's
    return are the GE's in a frame that waited, the CPU's in one that did not."""
    f = hw.Frame
    t = hw.Telemetry(
        frames=[
            f(0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),  # the title
            f(1, 1, 16683, 3, 3, 4, 0, 0, 0, 3, 0, 200, 0x0D),  # the fence waited: the GE drew to line 200
            f(2, 2, 50049, 5, 3, 9, 0, 0, 0, 273, 1, 10, 0x0D),  # a miss: the GE still drawing past the vblank
            f(3, 1, 66732, 5, 3, 9, 1, 0, 0, 273, 0, 280, 0x03),  # held by a stall
            f(4, 3, 116781, 6, 3, 12, 1, 1, 0, 273, 1, 100, 0x05),  # a miss after the channel's write: the CPU's
            f(5, 1, 133464, 6, 3, 12, 1, 1, 0, 4, 0, 90, 0x05),  # no fence wait: the CPU reached it at line 90
        ],
        ios=[(3, 8192, 1500)],
    )
    s = hw.frames(t)
    assert (s["frames"], s["session_frames"], s["missed"], s["dropped_vblanks"], s["worst_elapsed"]) == (6, 5, 2, 3, 3)
    assert (s["held"], s["fence_waits"], s["past_vblank"], s["ge_over"], s["cpu_over"]) == (1, 2, 2, 1, 1)
    assert (s["ge_lines_max"], s["cpu_lines_max"]) == (197, 86) and "ge_late" not in s
    assert (s["stalls"], s["clip_misses"], s["io_bytes"], s["io_us_max"], s["missed_after_io"]) == (1, 1, 8192, 1500, 1)


def test_the_background_saves_are_summed_up() -> None:
    """Lane SAVEPRIO: each of the safe point's saves of the system record (kind 2) from the frame it started in to the
    frame whose overlay saw it end: the start frame's miss (main's own work: the record and the utility's start) apart
    from the misses of the SAVE_NEAR - 1 frames after it (the utility's threads at work, even past the save's end), the
    time other threads took from main's phases in those frames, its frames and vblanks, the stalls while it ran; the
    other kinds only counted; one with no end row counted unfinished."""
    f = hw.Frame
    ph = (10, 10, 10, 10, 10, 950)  # 1000 us of phase walls a frame

    def frame(n: int, elapsed: int = 1, main: int = 1000) -> hw.Frame:
        stalls = 1 if n >= 12 else 0  # diag's count so far: a stall in frame 12
        return f(
            n, elapsed, 0, 0, 0, 0, stalls, 0, 0, 0, 0, 0, 0x05, end_vbl=0, end=0, phase_us=ph, run_us=(main, 0, 0)
        )

    frames = [frame(n) for n in range(200)]
    frames[10] = frame(10, elapsed=2)  # the start frame
    frames[12] = frame(12, elapsed=2, main=400)  # 600 us taken from main
    frames[13] = frame(13, main=700)  # 300 us taken
    frames[54] = frame(54, elapsed=3)  # the window's last frame (start + SAVE_NEAR - 1)
    frames[55] = frame(55, elapsed=2)  # past it
    t = hw.Telemetry(
        frames=frames,
        saves=[(3, 0, 1), (5, 0, 0), (10, 2, 1), (14, 2, 0), (14, 1, 1), (20, 1, 0), (150, 2, 1)],
    )
    s = hw.saves(t)
    assert s["started"] == {"app": 1, "player": 1, "background": 2} and (s["background"], s["unfinished"]) == (2, 1)
    first = s["each"][0]
    assert (first["start"], first["end"], first["frames"], first["vblanks"], first["stalls"]) == (10, 14, 4, 5, 1)
    assert (first["missed_at_start"], first["missed_after"], first["taken_after_us"]) == (1, 2, 900)
    assert s["each"][1] == {
        "start": 150,
        "end": None,
        "missed_at_start": 0,
        "missed_after": 0,
        "taken_after_us": 0,
        "ustarts": [],
    }
    assert (s["missed_at_start"], s["missed_after"], s["missed_near"]) == (1, 2, 3)
    assert (s["vblanks_p50"], s["vblanks_max"], s["stalls"]) == (5, 5, 1)
    assert hw.frames(t)["saves"] == s


def test_the_cpu_and_the_ge_are_told_apart_by_their_measured_lines() -> None:
    """Lane HITCHGE (ruling LR-162): the fence flag is a coin when the CPU is the longer side (the r38 run: three sways'
    64 ms CPU frames carried it in half of them; frames of 14-39 lines in 55 %), so a row of utsusemi-hwlink/2 carries
    the line and the vblank where the CPU reached the fence, and the frame is the GE's only when the fence waited past
    that by more than a line; a CPU frame over the period is put to the phase that took the longest (its wall time),
    with the threads' run time beside it."""
    f = hw.Frame
    ph = (100, 50, 900, 10, 20, 61000)  # input, loader, step, effects, ui, draw (us)
    t = hw.Telemetry(
        frames=[
            # the CPU reached the fence 3 vblanks and 229 lines after the hand-over; the fence's line moved by one
            f(
                1,
                4,
                16683,
                3,
                3,
                4,
                0,
                0,
                0,
                1,
                3,
                231,
                0x0D,
                end_vbl=3,
                end=230,
                phase_us=ph,
                run_us=(62000, 300, 900),
            ),
            # the GE: the CPU came at line 100, the fence returned past the vblank
            f(
                2,
                2,
                50049,
                5,
                3,
                9,
                0,
                0,
                0,
                1,
                1,
                10,
                0x0D,
                end_vbl=0,
                end=100,
                phase_us=(1,) * 6,
                run_us=(5000, 0, 0),
            ),
            # on time, the CPU the longer side by 40 lines
            f(3, 1, 66732, 5, 3, 9, 0, 0, 0, 1, 0, 41, 0x05, end_vbl=0, end=41, phase_us=(1,) * 6, run_us=(2300, 0, 0)),
        ]
    )
    s = hw.frames(t)
    assert s["lines_from"] == "measured" and (s["ge_over"], s["cpu_over"]) == (1, 1), "the CPU frame is not the GE's"
    assert (s["cpu_lines_max"], s["ge_lines_max"]) == (3 * 286 + 229, 286 + 9)
    assert s["cpu_over_by_phase"] == {"draw": 1} and s["phase_us_max"]["draw"] == 61000
    assert s["run_us_max"] == {"main": 62000, "loader": 300, "audio": 900}
    v1 = hw.frames(hw.Telemetry(frames=[f(1, 4, 16683, 3, 3, 4, 0, 0, 0, 1, 3, 231, 0x0D)]))
    assert v1["lines_from"] == "fence flag" and v1["ge_over"] == 1, "a utsusemi-hwlink/1 row keeps the flag's reading"


def test_the_opening_script_drives_the_title_auto_mode_and_the_end() -> None:
    lines = hw.opening_script(17830, 9000).splitlines()
    assert lines[0] == "utsusemi-pad/1"
    assert [x for x in lines if not x.startswith("#")][1:] == [
        "boot first",
        "title 60 CONFIRM",
        "session 0 L",
        "wait 0 CONFIRM",
        "op 17830 QUIT",
        "frame 9000 QUIT",
    ]


def test_the_opening_rules_are_the_channels() -> None:
    """The rules the product-path host test drives a choice with (us_test_hwlink.h HL_OPENING_RULES, test_app_end.c:
    the wait rule's Confirm takes the top option) are the opening script's."""
    text = (ROOT / "engine" / "tests" / "us_test_hwlink.h").read_text()
    found = re.search(r'#define HL_OPENING_RULES "([^"]*)"', text)
    assert found is not None
    script = [x for x in hw.opening_script(1, 2).splitlines() if x and not x.startswith("#")]
    assert [x for x in found[1].split("\\n") if x] == script[1:5]


def test_a_file_is_followed_while_it_is_written(tmp_path: Path) -> None:
    path = tmp_path / "telemetry.txt"

    def write() -> None:
        with path.open("w") as f:
            for row in ("utsusemi-hwlink/1\n", "op 3 0 BG_", "SET 0 0\n", "end 1\n", "frame 9\n"):
                f.write(row)
                f.flush()
                time.sleep(0.1)

    threading.Thread(target=write, daemon=True).start()
    got = list(hw.tail(path, 5.0))
    assert got == ["utsusemi-hwlink/1", "op 3 0 BG_SET 0 0", "end 1"]


def test_the_flags_are_the_channels() -> None:
    text = (ROOT / "engine" / "tests" / "us_test_hwlink.h").read_text()
    found = {m[0]: int(m[1], 16) for m in re.findall(r"#define HL_F_(\w+)\s+0x([0-9A-Fa-f]+)u", text)}
    assert found == hw.FLAGS
    kinds = re.search(r"typedef enum hl_save_kind_t \{([^}]*)\}", text)
    assert kinds is not None, "the save rows' kinds"
    names = [k.strip().removeprefix("HL_SAVE_").lower() for k in kinds[1].split(",")]
    assert names == [*hw.SAVE_KINDS, "kinds"], "the save rows' kinds in the channel's order"


def _channel(tmp_path: Path) -> Path:
    """A channel folder as a finished run leaves it: two presses, a session, an op, one dump, the exit path's quiet
    row, the end."""
    ch = tmp_path / "ch"
    (ch / "hwlink").mkdir(parents=True)
    rows = ["utsusemi-hwlink/1", "frame 0 1 0 0 0 0 0 0 0 0 0 5 0", "system 0 0", "press 0 1 2"]
    rows += ["frame 1 1 16683 1 0 0 0 0 0 5 0 9 5", "op 0 0 RET 0 0", "press 1 16 3", "dump 1"]
    rows += ["frame 2 1 16683 1 0 0 0 0 0 5 0 9 0", "quiet 2 4100 3 1 0 0", "end 2", "io 2 300 90"]
    (ch / hw.TELEMETRY).write_text("\n".join(rows) + "\n")
    (ch / "hwlink" / "dump_1.bmp").write_bytes(b"BM" + bytes(hw.HL_BMP_HEAD - 2 + 480 * 3 * 272))
    (ch / "perf.txt").write_text(
        f"frames=3\nhwlink_bad_lines=0\nhwlink_dropped=0\nhwlink_main_io=0\npool_blocks={POOL}\n"
    )
    return ch


def test_a_working_channel_has_no_problem_and_each_seed_is_one(tmp_path: Path) -> None:
    ch = _channel(tmp_path)
    assert hw.mechanics(ch, 2, 1) == []
    tele = ch / hw.TELEMETRY
    good = tele.read_text()
    seeds = {
        "no end row": good.replace("end 2\n", ""),
        "not frames 0 to 2": good.replace("frame 1 1 16683 1 0 0 0 0 0 5 0 9 5\n", ""),
        "malformed": good + "frame 3\n",
        "stopped": good + "stop US_E_IO_READ engine/src/io/io.c:88\n",
        "first line": good.replace("utsusemi-hwlink/1\n", ""),
        "no session frame": good.replace(" 9 5\n", " 9 0\n"),
        "no op rows": good.replace("op 0 0 RET 0 0\n", ""),
        "presses": good.replace("press 1 16 3\n", ""),
        "no system row": good.replace("system 0 0\n", ""),
        "card's system record": good.replace("system 0 0\n", "system 0 1\n"),
    }
    for what, text in seeds.items():
        tele.write_text(text)
        assert any(what in p for p in hw.mechanics(ch, 2, 1)), what
    tele.write_text(good)
    assert any("2 dumps" not in p and "1 dumps, want 2" in p for p in hw.mechanics(ch, 2, 2))
    (ch / "hwlink" / "dump_1.bmp").write_bytes(b"BM")
    assert any("dump_1.bmp" in p for p in hw.mechanics(ch, 2, 1))
    (ch / "dump.req").write_text("")
    assert any("not consumed" in p for p in hw.mechanics(ch, 2, 1))
    (ch / "perf.txt").write_text(f"hwlink_bad_lines=1\nhwlink_dropped=0\nhwlink_main_io=0\npool_blocks={POOL}\n")
    assert any("hwlink_bad_lines=1" in p for p in hw.mechanics(ch, 2, 1))


def test_main_making_a_file_or_link_call_while_a_session_plays_is_a_problem(tmp_path: Path) -> None:
    """Lane PERFIO: the build's watch counts the file and link calls main made while a session played (an open of
    dump.req over PSPLink's host0 waited behind the writer's appends: a PSP window's worst frames); a run with any,
    or whose perf.txt has no count (a build without the watch), is a problem naming the sites."""
    ch = _channel(tmp_path)
    assert hw.mechanics(ch, 2, 1) == []
    perf = ch / "perf.txt"
    good = perf.read_text()
    perf.write_text(
        good.replace("hwlink_main_io=0\n", "hwlink_main_io=3\nhwlink_main_io_frame=60\n")
        + "hwlink_main_io_sites=write stdout*2;open dump.req*1\n"
    )
    problems = hw.mechanics(ch, 2, 1)
    assert any("hwlink_main_io=3" in p and "frame 60" in p and "open dump.req*1" in p for p in problems), problems
    perf.write_text(good.replace("hwlink_main_io=0\n", ""))
    assert any("hwlink_main_io=None" in p for p in hw.mechanics(ch, 2, 1))


def test_a_run_that_ended_without_the_exit_path_is_a_problem(tmp_path: Path) -> None:
    """INV-SYS-10 (ruling LR-256): a run's end row must follow its `quiet` row, which says the loader parked, no file is
    open and the mixer's thread has returned; a build that exits from the QUIT itself writes none. Each seed: no row,
    the loader not parked, a file left open, the mixer still running."""
    ch = _channel(tmp_path)
    tele = ch / hw.TELEMETRY
    good = tele.read_text()
    assert hw.mechanics(ch, 2, 1) == []
    assert hw.quiet(hw.parse(good.splitlines())) == {
        "us": 4100, "files_at_quit": 3, "parked": True, "files": 0, "mixer": False, "quiet": True}  # fmt: skip
    for seed in ("", "quiet 2 4100 3 0 0 0\n", "quiet 2 4100 3 1 1 0\n", "quiet 2 4100 3 1 0 1\n"):
        tele.write_text(good.replace("quiet 2 4100 3 1 0 0\n", seed))
        assert any("did not leave through the exit path (INV-SYS-10)" in p for p in hw.mechanics(ch, 2, 1)), seed


def test_a_link_run_must_give_everything_back_and_unload_itself(tmp_path: Path) -> None:
    """Ruling LR-257 (INV-SYS-10): a link run's channel (hwcheck --link) holds the `link` row of an end that gave
    everything back and unloaded itself; a build that exits writes none. Each seed: no row, a park, an error in the
    giving back, a file open, a thread left, the partition not as before boot."""
    ch = _channel(tmp_path)
    tele = ch / hw.TELEMETRY
    good = tele.read_text().replace("end 2\n", "link 2 1 1 0 0 1\nend 2\n")
    tele.write_text(good)
    assert hw.mechanics(ch, 2, 1, linked=True) == [] and hw.mechanics(ch, 2, 1) == []
    assert hw.link(hw.parse(good.splitlines())) == {
        "way": "unloaded", "given": True, "files": 0, "threads_left": 0, "mem_back": True, "clean": True}  # fmt: skip
    seeds = ("", "link 2 2 1 0 0 1\n", "link 2 1 0 0 0 1\n", "link 2 1 1 1 0 1\n", "link 2 1 1 0 1 1\n",
             "link 2 1 1 0 0 0\n")  # fmt: skip
    for seed in seeds:
        tele.write_text(good.replace("link 2 1 1 0 0 1\n", seed))
        problems = hw.mechanics(ch, 2, 1, linked=True)
        assert any("did not give everything back and unload itself" in p for p in problems), seed


def test_a_followed_file_that_falls_silent_ends_the_following(tmp_path: Path) -> None:
    path = tmp_path / "telemetry.txt"
    path.write_text("utsusemi-hwlink/1\nframe 0 1 0 0 0 0 0 0 0 0 0 5 0\n")
    t0 = time.monotonic()
    got = list(hw.tail(path, 30.0, quiet=0.5))
    assert len(got) == 2 and time.monotonic() - t0 < 5.0  # the program fell silent: no end row came


def test_a_missed_frame_whose_screen_is_still_is_classed_still() -> None:
    """Ruling LR-296: a missed frame is a visible drop only where the screen moved, which the host model decides, never
    an assumption: hostrun's runs of frames showing one picture (`still` lines, drawn times). A row's scene time is the
    next frame's (app's clock moved by its vblanks), so a miss at row R is `still` when every frame drawn from row R-3's
    scene time to row R's lies in one run (the frame shown again, the late one, the skipped vblank's and the next). The
    background saves' utility starts (`ustart` rows) are summed by why, and a start counts as still on the host when the
    frames its word covers (still_horizon_frames vblanks from the start frame's drawn time) lie in one run."""
    f = hw.Frame
    v = 16683
    elapsed = {10: 2, 30: 2}  # two misses
    rows, scene = [], 0
    for n in range(60):
        scene += elapsed.get(n, 1) * v
        rows.append(f(n, elapsed.get(n, 1), scene, 0, 0, 0, 0, 0, 0, 1, 0, 100, 0x05))
    at = {r.n: r.scene_us for r in rows}
    still = [(at[6], at[25]), (at[28], at[29]), (at[44], at[58])]  # row 30: the frames leave the second run
    t = hw.Telemetry(frames=rows, saves=[(12, 2, 1), (20, 2, 0), (40, 2, 1), (50, 2, 0)], ustarts=[(13, 0), (41, 2)])
    s = hw.frames(t, still)
    assert (s["missed"], s["missed_still"], s["missed_visible"]) == (2, 1, 1)
    sv = s["saves"]
    assert sv["ustarts"] == {"still": 1, "urged": 0, "bound": 1} and sv["starts_host_still"] == 1
    assert [e["ustarts"] for e in sv["each"]] == [[(13, "still")], [(41, "bound")]]
    assert [e["starts_host_still"] for e in sv["each"]] == [1, 0]
    assert "missed_still" not in hw.frames(t) and "starts_host_still" not in hw.saves(t)  # no host model: no class
    assert hw.parse(["ustart 13 0", "ustart 41 2"]).ustarts == [(13, 0), (41, 2)]  # the build's rows
    # hostrun's lines: the runs, the proof of play's word, its runs
    run = hr.parse(["still 100 200", "still 300 400", "stillcheck 5 0 2", "stillruns 2 1 2 3 4", "hostrun: US_OK"])
    assert run.still == [(100, 200), (300, 400)] and run.stillcheck == (5, 0, 2)


def test_a_pool_other_than_the_planned_one_is_a_problem(tmp_path: Path) -> None:
    """Ruling LR-301: the boot takes the planned pool (the budget's, which the converter plans for) from the largest
    block left, never more: a run whose perf.txt says another pool, or none (a build before the cap), is a problem."""
    ch = _channel(tmp_path)
    perf = ch / "perf.txt"
    good = perf.read_text()
    for seed, want in ((str(POOL + 14), f"pool_blocks={POOL + 14}"), (None, "pool_blocks=None")):
        perf.write_text(good.replace(f"pool_blocks={POOL}\n", "" if seed is None else f"pool_blocks={seed}\n"))
        assert any(want in p and "planned" in p for p in hw.mechanics(ch, 2, 1)), seed
    perf.write_text(good)
    assert hw.mechanics(ch, 2, 1) == []
