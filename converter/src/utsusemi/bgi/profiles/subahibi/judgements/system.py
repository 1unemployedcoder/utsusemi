# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The judgements of the system, flow and flag commands."""

from ._common import Table

T = Table()
cmd = T.cmd

# ---- system / flow / flags -------------------------------------------------------------------

cmd(
    "0x110",
    category="system/flow/flags",
    status="proven",
    meaning="Wait N ms (0..60000); a click ends it when the player can act; snapshot of the state for a save "
    "meanwhile.",
    parameters=[{"arg": 1, "is": "time", "units": "ms"}],
    staging="waits",
    primitives="wait_time_key(ms, can-act, 113)",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:149"],
)
cmd(
    "0x111",
    category="system/flow/flags",
    status="proven",
    meaning="Wait for a click (an endless key-ended wait); its one site runs only when the player is not skipping.",
    parameters=[],
    staging="waits",
    primitives="wait_time_key(0x7fffffff, can-act, 113)",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:158"],
    notes="the auto trace of 9ccb7abf9a94fa6c stalls there by design (the driver gives no click): dispatched, never "
    "ended",
)
cmd(
    "0x112",
    category="system/flow/flags",
    status="proven",
    meaning="Timer base for 0x113: N > 0 moves the base on by N ms, 0 sets it to now.",
    parameters=[{"arg": 1, "is": "advance", "units": "ms"}],
    staging="immediate",
    primitives="get_ticks",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:163"],
)
cmd(
    "0x113",
    category="system/flow/flags",
    status="proven",
    meaning="Wait until the timer base + T ms (0..3600000); returns 1 when reached, 0 when a click ended it while "
    "0x114 "
    "allows that - timed sequences such as the credits synchronised with the music.",
    parameters=[{"arg": 1, "is": "target time", "units": "ms after the base"}],
    staging="waits",
    primitives="yield until get_ticks >= base + T",
    psp={"difficulty": "easy", "technique": "absolute-time wait on the audio clock"},
    evidence=["7984b8d75d0e287d:173"],
)
cmd(
    "0x114",
    category="system/flow/flags",
    status="proven",
    meaning="Let a click interrupt 0x113 waits (1) or not (0).",
    parameters=[{"arg": 1, "is": "0/1"}],
    staging="immediate",
    primitives="none (flag)",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:191"],
)
cmd(
    "0x118",
    category="system/flow/flags",
    status="proven",
    meaning="Set the scene name stored with a save (shown in the save slots); at most 79 bytes.",
    parameters=[{"arg": 1, "is": "scene name"}],
    staging="immediate",
    primitives="none (save header)",
    psp={"difficulty": "trivial", "technique": "save-dialog subtitle"},
    evidence=["7984b8d75d0e287d:210"],
)
cmd(
    "0x119",
    category="system/flow/flags",
    status="proven",
    meaning="Stop the player's skip mode here (if on) and flush pending input.",
    parameters=[],
    staging="immediate",
    primitives="sub_0920 (stop skip, wait), input_flush",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:223", "b566d4fa0f3a2c1c:284"],
)
cmd(
    "0x11b",
    category="system/flow/flags",
    status="proven",
    meaning="Set the in-game date (month 0..12, day 0..31) stored with a save.",
    parameters=[{"arg": 1, "is": "month"}, {"arg": 2, "is": "day"}],
    staging="immediate",
    primitives="none (save header)",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:244"],
)
cmd(
    "0x11c",
    category="system/flow/flags",
    status="proven",
    meaning="Set the comment stored with a save (the chapter/date line of a save slot); at most 80 bytes.",
    parameters=[{"arg": 1, "is": "comment"}],
    staging="immediate",
    primitives="none (save header)",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:254"],
)
cmd(
    "0x120",
    category="system/flow/flags",
    status="proven",
    meaning="Player control off (0: skip stopped, input blocked by layer 127, the window's menus disabled - an "
    "unskippable "
    "passage) or back on (1).",
    parameters=[{"arg": 1, "is": "0 off, 1 on"}],
    staging="immediate",
    primitives="sub_0920 + input_layer_push(127) / input_layer_pop(127), window refresh",
    interactions="the effect gate and every key-ended wait read this flag (0x15010+328)",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:267", "b566d4fa0f3a2c1c:247"],
)
cmd(
    "0x121",
    category="system/flow/flags",
    status="proven",
    meaning="Allow (1) or forbid (0) the skip key; flushes input.",
    parameters=[{"arg": 1, "is": "0/1"}],
    staging="immediate",
    primitives="set_skip_enable, input_flush",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:283"],
)
cmd(
    "0x122",
    category="system/flow/flags",
    status="proven",
    meaning="Allow (1) or forbid (0) loading from the message window / menu (LOAD, Q.LOAD).",
    parameters=[{"arg": 1, "is": "0/1"}],
    staging="immediate",
    primitives="window refresh",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:292", "e3dd504bb9e48c4b:456 (button enables)"],
)
cmd(
    "0x123",
    category="system/flow/flags",
    status="proven",
    meaning="Allow (1) or forbid (0) saving from the message window / menu (SAVE, Q.SAVE).",
    parameters=[{"arg": 1, "is": "0/1"}],
    staging="immediate",
    primitives="window refresh",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:299", "e3dd504bb9e48c4b:456 (button enables)"],
)
cmd(
    "0x124",
    category="system/flow/flags",
    status="proven",
    meaning="Force effects (1): durations are kept even when the config turns screen effects off (the effect gate); 0 "
    "restores.",
    parameters=[{"arg": 1, "is": "0/1"}],
    staging="immediate",
    primitives="none (flag read by the effect gate)",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:306", "b566d4fa0f3a2c1c:204"],
)
cmd(
    "0x125",
    category="system/flow/flags",
    status="proven",
    meaning="Scene override of the text display (mode, speed 0..55, auto wait 0..4) applied at once.",
    parameters=[
        {"arg": 1, "is": "override on/off"},
        {"arg": 2, "is": "speed", "notes": "0..55"},
        {"arg": 3, "is": "auto wait", "notes": "0..4"},
    ],
    staging="immediate",
    primitives="vector 0x13330 (b566d4fa0f3a2c1c sub_1dac)",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:312"],
)
cmd(
    "0x12c",
    category="system/flow/flags",
    status="proven",
    meaning="Return whether the player is skipping (check_skip) - scenes use it to make a passage unskippable only "
    "when it is watched.",
    parameters=[],
    staging="immediate",
    primitives="check_skip",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:330"],
)
cmd(
    "0x12d",
    category="debug",
    status="handler-only",
    meaning="Return a config flag or the auto-mode state (2e9216696d8447f0 position tool only).",
    parameters=[],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "not ported"},
    evidence=["7984b8d75d0e287d:335"],
)
cmd(
    "0x101",
    category="system/flow/flags",
    status="proven",
    meaning="Return the engine clock in ms (get_ticks).",
    parameters=[],
    staging="immediate",
    primitives="get_ticks",
    psp={"difficulty": "trivial"},
    evidence=["7984b8d75d0e287d:58"],
)
cmd(
    "0x104",
    category="debug",
    status="handler-only",
    meaning="Read the mouse position into an array (2e9216696d8447f0 position tool only).",
    parameters=[{"arg": 1, "is": "array"}],
    staging="immediate",
    primitives="get_mouse_pos",
    psp={"difficulty": "not ported"},
    evidence=["7984b8d75d0e287d:50"],
)
cmd(
    "0x139",
    category="UI/menu-only",
    status="handler-only",
    meaning="Gallery: register a CG thumbnail (page 0..11, thumbnail 0..19, name, content type, contents and their "
    "validity) in the gallery's work area (803a0b6401936de5, run by the title's gallery).",
    parameters="7 arguments named by the handler: page, thumbnail number, thumbnail name, content type, content count, "
    "content name array, content validity",
    staging="immediate",
    primitives="none (gallery table)",
    psp={"difficulty": "easy", "technique": "gallery data generated by the converter"},
    evidence=["7984b8d75d0e287d:358"],
)
cmd(
    "0x13a",
    category="UI/menu-only",
    status="handler-only",
    meaning="Scene replay: register a replay thumbnail (page, thumbnail 0..7, name, scene, enabled) "
    "(66b7594e6fdace7a).",
    parameters="5 arguments: page, thumbnail number, thumbnail name, scene name, enabled",
    staging="immediate",
    primitives="none (replay table)",
    psp={"difficulty": "easy", "technique": "replay data generated by the converter"},
    evidence=["7984b8d75d0e287d:390"],
)
cmd(
    "0x13c",
    category="UI/menu-only",
    status="handler-only",
    meaning="Gallery: check which of N contents were seen (the seen-graphics registry) into a validity array.",
    parameters=[
        {"arg": 1, "is": "validity array"},
        {"arg": 2, "is": "count", "notes": "1..128"},
        {"arg": 3, "is": "name array"},
    ],
    staging="immediate",
    primitives="gname_exists per name",
    psp={"difficulty": "easy", "technique": "seen flags in the PSP save"},
    evidence=["7984b8d75d0e287d:429"],
)

LIB = "a base token of 0e9dec63fbc73d2b (the interpreter's library)"
cmd(
    "0x0f0",
    category="system/flow/flags",
    status="proven",
    meaning="Run another scenario file as a subroutine (push the call stack, continue in it; back here when it ends).",
    parameters=[{"arg": 1, "is": "scenario file name"}],
    staging="immediate",
    primitives="none (interpreter)",
    psp={"difficulty": "trivial", "technique": "call between converted script units"},
    evidence=["0e9dec63fbc73d2b:822", "0e9dec63fbc73d2b:805 (sub_1f0c)"],
    notes=LIB,
)
cmd(
    "0x0f4",
    category="system/flow/flags",
    status="proven",
    meaning="End the scenario run (the interpreter returns 4): back to the title.",
    parameters=[],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "trivial"},
    evidence=["0e9dec63fbc73d2b:871"],
    notes=LIB,
)
cmd(
    "0x0e6",
    category="system/flow/flags",
    status="proven",
    meaning="Set global flag n (0..255) to 0/1 (lasting: kept across sessions - chapter unlocks, endings, gallery).",
    parameters=[{"arg": 1, "is": "flag", "notes": "0..255"}, {"arg": 2, "is": "value"}],
    staging="immediate",
    primitives="none (bit at global memory 160 + n/8)",
    psp={"difficulty": "trivial", "technique": "system save data"},
    evidence=["0e9dec63fbc73d2b:750"],
    notes=LIB,
)
cmd(
    "0x0e7",
    category="system/flow/flags",
    status="proven",
    meaning="Return global flag n (0..255).",
    parameters=[{"arg": 1, "is": "flag"}],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "trivial"},
    evidence=["0e9dec63fbc73d2b:762"],
    notes=LIB,
)
cmd(
    "0x0e4",
    category="system/flow/flags",
    status="proven",
    meaning="Set local flag n (0..2047) to 0/1 (this playthrough's; saved with the game).",
    parameters=[{"arg": 1, "is": "flag", "notes": "0..2047"}, {"arg": 2, "is": "value"}],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "trivial"},
    evidence=["0e9dec63fbc73d2b:727"],
    notes=LIB,
)
cmd(
    "0x0e5",
    category="system/flow/flags",
    status="proven",
    meaning="Return local flag n.",
    parameters=[{"arg": 1, "is": "flag"}],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "trivial"},
    evidence=["0e9dec63fbc73d2b:739"],
    notes=LIB,
)
cmd(
    "0x0e0",
    category="system/flow/flags",
    status="proven",
    meaning="Set local work word n (0..255) (this playthrough's; word 0 also receives each choice's result).",
    parameters=[{"arg": 1, "is": "word", "notes": "0..255"}, {"arg": 2, "is": "value"}],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "trivial"},
    evidence=["0e9dec63fbc73d2b:689"],
    notes=LIB,
)
cmd(
    "0x0e1",
    category="system/flow/flags",
    status="proven",
    meaning="Return local work word n.",
    parameters=[{"arg": 1, "is": "word"}],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "trivial"},
    evidence=["0e9dec63fbc73d2b:698"],
    notes=LIB,
)
cmd(
    "0x0e2",
    category="system/flow/flags",
    status="proven",
    meaning="Set global work word n (0..63) (lasting; e.g. which of the chapter 7 endings were seen).",
    parameters=[{"arg": 1, "is": "word", "notes": "0..63"}, {"arg": 2, "is": "value"}],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "trivial"},
    evidence=["0e9dec63fbc73d2b:708"],
    notes=LIB,
)
cmd(
    "0x0e3",
    category="system/flow/flags",
    status="proven",
    meaning="Return global work word n.",
    parameters=[{"arg": 1, "is": "word"}],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "trivial"},
    evidence=["0e9dec63fbc73d2b:717"],
    notes=LIB,
)
cmd(
    "0x0a0",
    category="system/flow/flags",
    status="proven",
    meaning="Return a random number below n (sys.random).",
    parameters=[{"arg": 1, "is": "n"}],
    staging="immediate",
    primitives="random",
    psp={"difficulty": "trivial"},
    evidence=["0e9dec63fbc73d2b:669"],
    notes=LIB,
)
for tok, _name, line, what in (
    ("0x081", "memclr", 566, "Clear n bytes at an address"),
    ("0x090", "strcpy", 589, "Copy a string"),
    ("0x091", "strcat", 596, "Concatenate two strings into a destination"),
    ("0x098", "itoa", 634, "Write a number as text, zero-padded to 0..9 digits"),
):
    cmd(
        tok,
        category="debug",
        status="handler-only",
        meaning=f"{what} (used only by the 2e9216696d8447f0 position tool).",
        parameters="pointers and values as named",
        staging="immediate",
        primitives="none (interpreter library)",
        psp={"difficulty": "not ported"},
        evidence=[f"0e9dec63fbc73d2b:{line}"],
        notes=LIB,
    )
cmd(
    "0x0f9",
    category="debug",
    status="handler-only",
    meaning="Show a message box with the text and the script position (2e9216696d8447f0 tool only).",
    parameters=[{"arg": 1, "is": "text"}],
    staging="waits",
    primitives="ext0.msg_box_notice",
    psp={"difficulty": "not ported"},
    evidence=["0e9dec63fbc73d2b:918"],
    notes=LIB,
)
cmd(
    "0x0fc",
    category="debug",
    status="handler-only",
    meaning="Pick a compiled script file with a file dialog (a script folder's file); returns 1 on a pick (the debug "
    "Test scenario only).",
    parameters=[{"arg": 1, "is": "result buffer"}],
    staging="waits",
    primitives="get_base_path, file_dialog",
    psp={"difficulty": "not ported"},
    evidence=["0e9dec63fbc73d2b:936"],
    notes=LIB,
)
