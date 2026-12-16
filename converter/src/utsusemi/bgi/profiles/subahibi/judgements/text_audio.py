# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The judgements of the text and the voice / audio commands."""

from ._common import DUR, S0_AUD, S0_VID, Table

T = Table()
cmd = T.cmd

# ---- text ----------------------------------------------------------------------------------------

cmd(
    "0x140",
    category="text",
    status="proven",
    meaning="Show one message (speaker name in the name plate, text typed out, ruby applied) in the message window "
    "and, with the two flags set, wait for the player or auto mode, then push the line to the backlog.",
    parameters=[
        {"arg": 1, "is": "text (Shift-JIS)", "notes": "a trailing '&' continues the line in the next msg"},
        {"arg": 2, "is": "speaker name, 0 for narration"},
        {"arg": 3, "is": "instant", "notes": "1: the whole text at once, no typing (text_out_styled 'instant')"},
        {
            "arg": 4,
            "is": "wait at the end",
            "notes": "1: wait for a click / auto-advance (text_out_styled 'waitAtEnd')",
        },
        {"arg": 5, "is": "line end", "notes": "1: finish the line - ADV page break, NVL newline, backlog push"},
    ],
    staging="waits",
    primitives="text_set_start_delay / text_out_styled (the text engine types it at the configured speed), "
    "text_set_auto_advance(1, ms) in auto mode, ruby_parse, ring_push (backlog); name plate drawn by "
    "window_draw_to_frame",
    timing="typed at the text speed (0x145 / 0x125 / config); in auto mode the advance starts when the voice of the "
    "line ends (text_set_start_delay = the voice's remaining ms) and waits a delay proportional to the line's "
    "length in bytes: (4 - w) x bytes x 22.5 ms for the auto-wait setting w < 5, else (55 - w) x bytes x 1.8 ms "
    "(w from the config or 0x125); lines starting with an opening bracket get an indent code; skip draws at once",
    interactions="the voice of the preceding 0x1a5/0x1a4 is attached to the backlog entry (a99abe5292620a89 sub_0429 "
    "copies the current-voice record) and paces auto mode; ruby from 0x14b; cursor from 0x146/0x147; font 0x14c; "
    "style 0x158",
    psp={
        "difficulty": "moderate",
        "technique": "pre-laid-out pages (converter step 5) drawn from a glyph atlas; "
        "typewriter reveal per glyph; auto-advance from voice end + length",
    },
    evidence=[
        "a99abe5292620a89:73 (sub_0429: backlog push with the voice record)",
        "a99abe5292620a89:49 (sub_0293: name plate)",
        "a99abe5292620a89:186 (start delay = remaining voice)",
        "a99abe5292620a89:203 (auto-advance from the length)",
        "a99abe5292620a89:325 (argument order; '&')",
        "OpenBGI's styled text output (instant, waitAtEnd; provenance.md PF-8)",
    ],
)

cmd(
    "0x141",
    category="text",
    status="proven",
    meaning="New page: close the current text into the backlog and clear the message window (a form feed the text "
    "engine animates; plain clear when skipping); returns 0.",
    parameters=[],
    staging="immediate",
    primitives='text_out("\\f") or window_clear; window_get_cursor',
    psp={"difficulty": "easy", "technique": "page break in the laid-out text stream"},
    evidence=["a99abe5292620a89:373"],
)

cmd(
    "0x142",
    category="text",
    status="proven",
    meaning="Line break in the message window (a newline drawn at the cursor in the current speaker colour).",
    parameters=[],
    staging="immediate",
    primitives='draw_text_styled("\\n")',
    psp={"difficulty": "trivial", "technique": "part of the laid-out page"},
    evidence=["a99abe5292620a89:416"],
)

cmd(
    "0x143",
    category="text",
    status="proven",
    meaning="Put a line into the backlog without showing it (text shown as a picture, e.g. chapter title cards and "
    "quotes).",
    parameters=[{"arg": 1, "is": "speaker name, 0 for none"}, {"arg": 2, "is": "text"}],
    staging="immediate",
    primitives="ruby_parse, ring_push (backlog only)",
    psp={"difficulty": "trivial", "technique": "backlog entry in the converted script"},
    evidence=["a99abe5292620a89:427"],
)

cmd(
    "0x144",
    category="text",
    status="proven",
    meaning="Switch backlog recording off (1) or on (0) (a99abe5292620a89's backlog push returns at once while it is "
    "set).",
    parameters=[{"arg": 1, "is": "1 off, 0 on"}],
    staging="immediate",
    primitives="none (a flag)",
    psp={"difficulty": "trivial"},
    evidence=["a99abe5292620a89:435", "a99abe5292620a89:73 (sub_0429 returns while set)"],
)

cmd(
    "0x145",
    category="text",
    status="proven",
    meaning="Override the text display speed (mode 1, speed 0..55) or return to the player's setting (mode 0); applied "
    "through 1e8e670b4402f093 unless 0x125 holds a scene override.",
    parameters=[{"arg": 1, "is": "override on/off"}, {"arg": 2, "is": "speed", "notes": "0..55 (handler check)"}],
    staging="immediate",
    primitives="load_program 1e8e670b4402f093",
    psp={"difficulty": "trivial", "technique": "typewriter speed parameter"},
    evidence=["a99abe5292620a89:441"],
)

cmd(
    "0x146",
    category="text",
    status="proven",
    meaning="Place the text cursor in character cells (column, line) of the message window's text area.",
    parameters=[{"arg": 1, "is": "column"}, {"arg": 2, "is": "line"}],
    staging="immediate",
    primitives="window_get_text_area, window_set_cursor",
    psp={"difficulty": "easy", "technique": "layout position; re-laid out for 480x272 by the converter"},
    evidence=["a99abe5292620a89:481", "a99abe5292620a89:457 (sub_1993)"],
)

cmd(
    "0x147",
    category="text",
    status="proven",
    meaning="Place the text cursor before the next text: unit 0 = character cells (34 px font, line pitch 134 %), "
    "unit 1 = pixels; vertical writing (style >= 3) maps x/y accordingly.",
    parameters=[{"arg": 1, "is": "unit", "notes": "0 cells, 1 pixels"}, {"arg": 2, "is": "x"}, {"arg": 3, "is": "y"}],
    staging="immediate",
    primitives="window_get_text_area, window_set_cursor",
    psp={"difficulty": "easy", "technique": "layout position (converter re-lays out for the PSP window)"},
    evidence=["a99abe5292620a89:488", "a99abe5292620a89:457 (sub_1993)"],
)

cmd(
    "0x14b",
    category="text",
    status="proven",
    meaning="Ruby (furigana) for the next message: base text and its reading, also kept for the backlog.",
    parameters=[{"arg": 1, "is": "base text"}, {"arg": 2, "is": "reading"}],
    staging="immediate",
    primitives="ruby_set",
    psp={
        "difficulty": "moderate",
        "technique": "ruby in the glyph layout (JP); the EN port drops or keeps it per line",
    },
    evidence=["a99abe5292620a89:513"],
)

cmd(
    "0x14c",
    category="text",
    status="proven",
    meaning="Set the message font: face 0..2, size 8..200 px, weight 0..1.",
    parameters=[
        {"arg": 1, "is": "face", "notes": "0..2"},
        {"arg": 2, "is": "size", "units": "px at 1280x960"},
        {"arg": 3, "is": "weight", "notes": "0 normal, 1 bold"},
    ],
    staging="immediate",
    primitives="window_set_font",
    psp={"difficulty": "easy", "technique": "font/size selection in the laid-out text (atlas per size)"},
    evidence=["a99abe5292620a89:523"],
)

cmd(
    "0x151",
    category="text",
    status="proven",
    meaning="Hide the message window with the default 150 ms fade (and take its input layers).",
    parameters=[],
    staging="immediate",
    primitives="obj fade of the message window (sub_420c), input_layer_push",
    timing="150 ms, " + DUR,
    psp={"difficulty": "easy", "technique": "window layer alpha fade"},
    evidence=["a99abe5292620a89:649", "a99abe5292620a89:622 (sub_22d2)"],
)

cmd(
    "0x152",
    category="text",
    status="proven",
    meaning="Show the message window with a fade of N ms.",
    parameters=[{"arg": 1, "is": "fade", "units": "ms"}],
    staging="immediate",
    primitives="message-window fade in (sub_420c), input_layer_pop",
    timing=DUR,
    psp={"difficulty": "easy", "technique": "window layer alpha fade"},
    evidence=["a99abe5292620a89:616", "a99abe5292620a89:586 (sub_2199)"],
)

cmd(
    "0x153",
    category="text",
    status="proven",
    meaning="Hide the message window with a fade of N ms.",
    parameters=[{"arg": 1, "is": "fade", "units": "ms"}],
    staging="immediate",
    primitives="message-window fade out (sub_420c), input_layer_push",
    timing=DUR,
    psp={"difficulty": "easy", "technique": "window layer alpha fade"},
    evidence=["a99abe5292620a89:654", "a99abe5292620a89:622 (sub_22d2)"],
)

cmd(
    "0x158",
    category="text",
    status="proven",
    meaning="Switch the message style: 0 = window at the bottom (ADV), 1 = full-screen page (NVL); the window fades "
    "out "
    "(150 ms) and the window manager thread rebuilds it; returns 0.",
    parameters=[{"arg": 1, "is": "style", "notes": "0..1 (handler check)"}],
    staging="immediate",
    primitives="obj_set_fade steps + present (fade out), window_delete/create/set_text_area/set_font on the "
    "d280d81e18d7f219 thread",
    psp={"difficulty": "moderate", "technique": "two window layouts (ADV / NVL), both re-designed for 480x272"},
    evidence=["a99abe5292620a89:711"],
)

cmd(
    "0x15e",
    category="text",
    status="proven",
    meaning="Show (1) or hide (0) the message window's button bar (the icon window 0x122e8) with a 150 ms fade "
    "(fade target 0 = shown, 256 = gone, as msg_158's fade-out steps show).",
    parameters=[{"arg": 1, "is": "1 show, 0 hide"}],
    staging="immediate",
    primitives="obj_fade_ex on the icon window",
    psp={"difficulty": "easy", "technique": "UI layer visibility (the PSP has no button bar; maps to the hint strip)"},
    evidence=["a99abe5292620a89:772", "d280d81e18d7f219:50 (the icon window)"],
)

# ---- voice / audio -------------------------------------------------------------------------------

cmd(
    "0x1a5",
    category="voice/audio",
    status="proven",
    meaning="Play a voice file on voice channel 0 (SE slot 24) at full volume, unless that character's voice is "
    "switched off in the config (prefix table); note its length for auto mode and the backlog.",
    parameters=[{"arg": 1, "is": "voice file (data04xxx.arc)"}],
    staging="immediate",
    primitives="file_exists, se_load_ex(24, ...), se_play(24, 128, 64) -> length ms",
    interactions="the next 0x140 takes the voice into its backlog entry and paces auto mode by its end; 0x1a7 waits "
    "for it",
    psp={"difficulty": "moderate", "technique": S0_AUD + "; per-character mute; length known at convert time"},
    evidence=["200e6c0b8c2c7e73:403", "200e6c0b8c2c7e73:330 (sub_0deb: prefix table, config mute, record)"],
)

cmd(
    "0x1a4",
    category="voice/audio",
    status="proven",
    meaning="Play a voice file on voice channel 0..7 (SE slot 24+ch) at a volume.",
    parameters=[
        {"arg": 1, "is": "channel", "notes": "0..7"},
        {"arg": 2, "is": "voice file"},
        {"arg": 3, "is": "volume", "notes": "0..128"},
    ],
    staging="immediate",
    primitives="se_load_ex(24+ch), se_play(24+ch, vol, 64)",
    psp={"difficulty": "moderate", "technique": S0_AUD},
    evidence=["200e6c0b8c2c7e73:393", "200e6c0b8c2c7e73:330"],
)

cmd(
    "0x1a6",
    category="voice/audio",
    status="proven",
    meaning="Stop the voice on channel 0..7 at once.",
    parameters=[{"arg": 1, "is": "channel"}],
    staging="immediate",
    primitives="se_stop(24+ch)",
    psp={"difficulty": "easy"},
    evidence=["200e6c0b8c2c7e73:411"],
)

cmd(
    "0x1a7",
    category="voice/audio",
    status="proven",
    meaning="Wait until the voice on channel 0..7 has finished (not when skipping; a click ends the wait), then stop "
    "it.",
    parameters=[{"arg": 1, "is": "channel"}],
    staging="waits",
    primitives="wait_time_key(remaining ms), se_stop(24+ch)",
    psp={"difficulty": "easy", "technique": "wait on the voice's end time"},
    evidence=["200e6c0b8c2c7e73:420"],
)

cmd(
    "0x1a0",
    category="voice/audio",
    status="proven",
    meaning="Play a one-shot sound effect on SE channel 0..7 (slot 16+ch) with volume and pan; not while skipping.",
    parameters=[
        {"arg": 1, "is": "channel", "notes": "0..7"},
        {"arg": 2, "is": "SE file (data03xxx.arc)"},
        {"arg": 3, "is": "volume", "notes": "0..128"},
        {"arg": 4, "is": "pan", "notes": "0..128, 64 centre"},
    ],
    staging="immediate",
    primitives="se_load_ex(16+ch), se_play(16+ch, vol, pan)",
    psp={"difficulty": "easy", "technique": S0_AUD},
    evidence=["200e6c0b8c2c7e73:270", "200e6c0b8c2c7e73:251 (sub_09fd)"],
)

cmd(
    "0x1a1",
    category="voice/audio",
    status="proven",
    meaning="Play a one-shot sound effect on SE channel 0 (slot 16), centred, at a volume.",
    parameters=[{"arg": 1, "is": "SE file"}, {"arg": 2, "is": "volume", "notes": "0..128"}],
    staging="immediate",
    primitives="se_load_ex(16), se_play(16, vol, 64)",
    psp={"difficulty": "easy", "technique": S0_AUD},
    evidence=["200e6c0b8c2c7e73:281"],
)

cmd(
    "0x1a2",
    category="voice/audio",
    status="proven",
    meaning="Fade out the sound effect on SE channel 0..7 over 500 ms.",
    parameters=[{"arg": 1, "is": "channel"}],
    staging="immediate",
    primitives="se_fade_out(16+ch, 500)",
    psp={"difficulty": "easy"},
    evidence=["200e6c0b8c2c7e73:296"],
)

cmd(
    "0x1a3",
    category="voice/audio",
    status="proven",
    meaning="Wait until the sound effect on SE channel 0..7 has finished (not when skipping), then fade it out (500 "
    "ms).",
    parameters=[{"arg": 1, "is": "channel"}],
    staging="waits",
    primitives="wait_time_key(remaining), se_fade_out(16+ch, 500)",
    psp={"difficulty": "easy"},
    evidence=["200e6c0b8c2c7e73:313"],
)

BGM_GROUP = {"0x18": ("BGM", 0), "0x19": ("ambient/second music", 4)}
for tok, grp, base, play_line, stop_line, fade_line, vol_line in (
    ("0x180", "BGM", 0, 176, 186, 191, 196),
    ("0x190", "ambience", 4, 201, 211, 216, 221),
    ("0x198", "third music group", 8, 226, 236, 241, 246),
):
    t = int(tok, 16)
    names = {
        "BGM": "BGM",
        "ambience": "ambient sound (environment loop)",
        "third music group": "music/loop on the third group",
    }
    cmd(
        f"0x{t:03x}",
        category="voice/audio",
        status="proven",
        meaning=f"Start a looping {names[grp]} on channel 0..3 of group {base} (stream {base}+ch): at volume 0 faded "
        "in "
        f"over N ms (at once when 0); the same file already playing only changes its volume (200 ms).",
        parameters=[
            {"arg": 1, "is": "channel", "notes": "0..3"},
            {"arg": 2, "is": "file (data05xxx.arc)"},
            {"arg": 3, "is": "volume", "notes": "0..128"},
            {"arg": 4, "is": "fade-in", "units": "ms"},
        ],
        staging="immediate",
        primitives="bgm_pause, bgm_play(stream, arc, name, vol0, 64), bgm_pause(.., 1), bgm_fade_volume",
        timing="fade-in " + DUR,
        psp={
            "difficulty": "moderate",
            "technique": S0_AUD + "; up to 3 groups of streams can overlap (BGM + ambience)",
        },
        evidence=[f"200e6c0b8c2c7e73:{play_line}", "200e6c0b8c2c7e73:46 (sub_0245)"],
    )
    cmd(
        f"0x{t + 4:03x}",
        category="voice/audio",
        status="proven",
        meaning=f"Stop the {names[grp]} on channel 0..3 of group {base} with a 400 ms fade-out.",
        parameters=[{"arg": 1, "is": "channel"}],
        staging="immediate",
        primitives=f"bgm_fade_out({base}+ch, 400)",
        psp={"difficulty": "easy"},
        evidence=[f"200e6c0b8c2c7e73:{stop_line}", "200e6c0b8c2c7e73:118 (sub_0634)"],
    )
    cmd(
        f"0x{t + 5:03x}",
        category="voice/audio",
        status="proven",
        meaning=f"Fade the {names[grp]} on channel 0..3 of group {base} out over N ms and stop it; wait flag 1 waits "
        f"for the fade (a click ends the wait), 0 leaves it to a monitor thread (76b520cb7a907882).",
        parameters=[
            {"arg": 1, "is": "channel"},
            {"arg": 2, "is": "fade-out", "units": "ms"},
            {"arg": 3, "is": "wait", "notes": "0/1"},
        ],
        staging="immediate",
        primitives="bgm_fade_volume(stream, 0, ms); wait_time_key + bgm_fade_out(50) or spawn 76b520cb7a907882",
        timing="fade " + DUR,
        psp={"difficulty": "easy", "technique": "mixer volume ramp then stop"},
        evidence=[f"200e6c0b8c2c7e73:{fade_line}", "200e6c0b8c2c7e73:131 (sub_06b6)"],
    )
    cmd(
        f"0x{t + 6:03x}",
        category="voice/audio",
        status="proven",
        meaning=f"Change the volume of the {names[grp]} on channel 0..3 of group {base} to V over N ms (keeps "
        "playing).",
        parameters=[
            {"arg": 1, "is": "channel"},
            {"arg": 2, "is": "volume", "notes": "0..128"},
            {"arg": 3, "is": "time", "units": "ms"},
        ],
        staging="immediate",
        primitives="bgm_fade_volume(stream, vol, ms)",
        timing=DUR,
        psp={"difficulty": "easy", "technique": "mixer volume ramp"},
        evidence=[f"200e6c0b8c2c7e73:{vol_line}", "200e6c0b8c2c7e73:161 (sub_0805)"],
    )

cmd(
    "0x1bf",
    category="movie",
    status="proven",
    meaning="Play a movie full screen (1280x960) over the game, which is hidden meanwhile; mode 1 = a click skips, "
    "2 = a click skips once it has been seen, 0 = only Esc; volume from the config's movie/BGM settings.",
    parameters=[
        {"arg": 1, "is": "movie name"},
        {"arg": 2, "is": "skip mode", "notes": "0 Esc only, 1 click, 2 click if seen"},
    ],
    staging="waits",
    primitives="display_enable(0), movie_volume, movie_play(name, 0, 0, 1280, 960), movie_playing poll, "
    "movie_stop, display_enable(1)",
    psp={"difficulty": "moderate", "technique": S0_VID + "; skip rules from the seen-registry"},
    evidence=["200e6c0b8c2c7e73:569"],
)
