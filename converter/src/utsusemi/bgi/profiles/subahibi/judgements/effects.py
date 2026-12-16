# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The judgements of the filter, effect, sprite and choice commands."""

from ._common import DUR, S0_FILT, Table

T = Table()
cmd = T.cmd

# ---- filters / effects ---------------------------------------------------------------------------

FIL = (
    "the engine's colour filter object over the whole scene (84ee5e219b1e0fa0:502 sub_1eb7; "
    "OpenBGI's filter kinds 0..3, provenance.md PF-8)"
)
cmd(
    "0x380",
    category="filter",
    status="proven",
    meaning="Lay a colour filter over the screen, fading in over N ms: kind 0 blend toward the colour, 1 add the "
    "colour, "
    "2 tint by luminance (monochrome/sepia), 3 toward the XOR of the colour (negative), at a strength 0..256.",
    parameters=[
        {"arg": 1, "is": "kind", "notes": "0..3"},
        {"arg": 2, "is": "red", "notes": "0..255"},
        {"arg": 3, "is": "green"},
        {"arg": 4, "is": "blue"},
        {"arg": 5, "is": "strength", "notes": "0..256"},
        {"arg": 6, "is": "progress curve", "notes": "0..15"},
        {"arg": 7, "is": "fade", "units": "ms"},
        {"arg": 8, "is": "wait"},
    ],
    staging="immediate",
    primitives="filter_create, filter_set_bitmap(kind, colour, ...), filter_show, level tween (sub_41a1)",
    timing=DUR,
    interactions=FIL,
    psp={
        "difficulty": "moderate",
        "technique": "kind 0/1: one blended / additive colour quad (trivial); kind 2: "
        + S0_FILT
        + "; kind 3 at partial strength: negative pass + blend",
    },
    evidence=["84ee5e219b1e0fa0:526"],
)
cmd(
    "0x388",
    category="filter",
    status="proven",
    meaning="Take the colour filter off, fading out over N ms.",
    parameters=[{"arg": 1, "is": "fade", "units": "ms"}, {"arg": 2, "is": "wait"}],
    staging="immediate",
    primitives="obj_fade_ex(filter, 0, ms), filter_delete",
    timing=DUR,
    psp={"difficulty": "easy"},
    evidence=["84ee5e219b1e0fa0:541"],
)
for tok, kind, col, line, what, psp in (
    ("0x390", 0, "black", 557, "fade the screen to black", {"difficulty": "trivial", "technique": "black quad alpha"}),
    ("0x391", 0, "white", 564, "fade the screen to white", {"difficulty": "trivial", "technique": "white quad alpha"}),
    (
        "0x392",
        1,
        "white",
        571,
        "brighten the screen additively to white (flash / overexposure)",
        {"difficulty": "easy", "technique": "additive white quad"},
    ),
    (
        "0x393",
        2,
        "white",
        578,
        "turn the screen monochrome (luminance tint with white)",
        {"difficulty": "moderate", "technique": S0_FILT},
    ),
    (
        "0x394",
        3,
        "white",
        585,
        "turn the screen negative (XOR white)",
        {
            "difficulty": "moderate",
            "technique": "logic-op negative 0.46 ms (Stage 0); partial strength needs a blend with the plain frame",
        },
    ),
):
    cmd(
        tok,
        category="filter",
        status="proven",
        meaning=f"Colour filter preset: {what}, fading in over N ms (kind {kind}, {col}, full strength).",
        parameters=[{"arg": 1, "is": "fade", "units": "ms"}, {"arg": 2, "is": "wait"}],
        staging="immediate",
        primitives=f"sub_1eb7(wait, 0, ms, 256, {col}, kind {kind})",
        timing=DUR,
        interactions=FIL,
        psp=psp,
        evidence=[f"84ee5e219b1e0fa0:{line}"],
    )

EF = (
    "a full-screen effector over everything below it (84ee5e219b1e0fa0:316 sub_13ef / :364 sub_1648; OpenBGI "
    "effector: mode 0 displacement by a vector map, 1 horizontal blur; provenance.md PF-8)"
)
cmd(
    "0x340",
    category="filter",
    status="proven",
    meaning="Blur the whole screen horizontally (the effector's 'gradient' mode) at a strength 0..256, fading in over "
    "N ms.",
    parameters=[
        {"arg": 1, "is": "strength", "notes": "0..256"},
        {"arg": 2, "is": "fade", "units": "ms"},
        {"arg": 3, "is": "wait", "notes": "read and not used: the command always blocks until the fade ends"},
    ],
    staging="immediate",
    primitives="effector_create, effector_set_gradient(e, 1, strength), effector_show, obj_fade_ex; the fade "
    "tweens the half-width linearly from the previous strength (0 when no blur is on)",
    timing=DUR,
    interactions=EF,
    psp={
        "difficulty": "hard",
        "technique": "render-to-texture of the frame + horizontal blur (downscale/upscale or "
        "offset passes); not measured in Stage 0",
    },
    evidence=["84ee5e219b1e0fa0:336", "docs/design/analysis/A-3.md section 3.2"],
)
cmd(
    "0x348",
    category="filter",
    status="proven",
    meaning="Take the blur off, fading out over N ms.",
    parameters=[
        {"arg": 1, "is": "fade", "units": "ms"},
        {"arg": 2, "is": "wait", "notes": "read and not used: the command always blocks until the fade ends"},
    ],
    staging="immediate",
    primitives="obj_fade_ex(effector, 0, ms), effector_delete",
    timing=DUR,
    psp={"difficulty": "easy"},
    evidence=["84ee5e219b1e0fa0:348", "docs/design/analysis/A-3.md section 3.2"],
)
cmd(
    "0x350",
    category="camera/screen effect",
    status="proven",
    meaning="Magnify a rectangle of the screen to the full screen (a displacement map that stretches x, y, w, h), "
    "fading in over N ms.",
    parameters=[
        {"arg": 1, "is": "x"},
        {"arg": 2, "is": "y"},
        {"arg": 3, "is": "width", "notes": "2..8000"},
        {"arg": 4, "is": "height", "notes": "2..6000"},
        {"arg": 5, "is": "level"},
        {"arg": 6, "is": "fade", "units": "ms"},
        {"arg": 7, "is": "wait"},
    ],
    staging="immediate",
    primitives="bmp_create(map), vec_stretch_range, effector_set_vector, obj_fade_ex",
    timing=DUR,
    interactions=EF,
    psp={"difficulty": "moderate", "technique": "render-to-texture + one scaled quad of the sub-rectangle"},
    evidence=["84ee5e219b1e0fa0:389"],
)
cmd(
    "0x351",
    category="filter",
    status="proven",
    meaning="Diffuse the screen: random per-pixel displacement of a strength 0..256, fading in over N ms.",
    parameters=[
        {"arg": 1, "is": "strength", "notes": "0..256"},
        {"arg": 2, "is": "level"},
        {"arg": 3, "is": "fade", "units": "ms"},
        {"arg": 4, "is": "wait"},
    ],
    staging="immediate",
    primitives="bmp_create(map), vec_random, effector_set_vector, obj_fade_ex",
    timing=DUR,
    interactions=EF,
    psp={
        "difficulty": "no known technique",
        "technique": "the GE has no per-pixel displacement; an approximation "
        "(jittered tile mesh of the captured frame) is to be designed and measured",
    },
    evidence=["84ee5e219b1e0fa0:413"],
)
cmd(
    "0x358",
    category="filter",
    status="proven",
    meaning="Take the displacement effect (0x350/0x351) off, fading out over N ms.",
    parameters=[{"arg": 1, "is": "fade", "units": "ms"}, {"arg": 2, "is": "wait"}],
    staging="immediate",
    primitives="obj_fade_ex(effector, 0, ms), effector_delete, bmp_free",
    timing=DUR,
    psp={"difficulty": "easy"},
    evidence=["84ee5e219b1e0fa0:485"],
)

cmd(
    "0x3c0",
    category="camera/screen effect",
    status="proven",
    meaning="Start the particle layer (as configured by 0x3c4..0x3ca: here the floating lights of 0x3c7), fading in "
    "over N ms.",
    parameters=[{"arg": 1, "is": "fade", "units": "ms"}],
    staging="immediate",
    primitives="load_program 98c81858e96a6256 (creates the ext1 particle object), obj_fade_ex",
    timing=DUR,
    interactions="removed by any screen transition (sub_0dc7 deletes particles)",
    psp={"difficulty": "moderate", "technique": "CPU particle update + GE point sprites at the PSP's resolution"},
    evidence=["84ee5e219b1e0fa0:598"],
)
cmd(
    "0x3c1",
    category="camera/screen effect",
    status="proven",
    meaning="Stop the particle layer, fading out over N ms.",
    parameters=[{"arg": 1, "is": "fade", "units": "ms"}],
    staging="immediate",
    primitives="obj_fade_ex, ext1.ptcl_delete",
    psp={"difficulty": "easy"},
    evidence=["84ee5e219b1e0fa0:610"],
)
cmd(
    "0x3c7",
    category="camera/screen effect",
    status="proven",
    meaning="Configure the particles as floating lights (light-source speed 0, amount 0..21); applied now if they run.",
    parameters=[{"arg": 1, "is": "speed", "notes": "0 only (handler)"}, {"arg": 2, "is": "amount", "notes": "0..21"}],
    staging="immediate",
    primitives="98c81858e96a6256 modes 2, 9, 10 when active",
    psp={"difficulty": "moderate", "technique": "as 0x3c0"},
    evidence=["84ee5e219b1e0fa0:676"],
)
cmd(
    "0x3d0",
    category="camera/screen effect",
    status="proven",
    meaning="Start (1) or stop (0) the rain layer, optionally masked by a picture, fading over N ms.",
    parameters=[
        {"arg": 1, "is": "on/off"},
        {"arg": 2, "is": "mask picture or 0"},
        {"arg": 3, "is": "fade", "units": "ms"},
    ],
    staging="immediate",
    primitives="load_program 42c0720f56667ee3 (ext1 rain object) / ext1.rain_delete, obj_fade_ex",
    interactions="parameters from 0x3d2/0x3d4/0x3d6/0x3d8; removed by screen transitions",
    psp={"difficulty": "moderate", "technique": "CPU-driven rain streaks as GE lines/sprites"},
    evidence=["84ee5e219b1e0fa0:746"],
)
cmd(
    "0x3d2",
    category="camera/screen effect",
    status="proven",
    meaning="Set the rain colour and opacity (RGB 0..255, transparency 0..255).",
    parameters=[
        {"arg": 1, "is": "red"},
        {"arg": 2, "is": "green"},
        {"arg": 3, "is": "blue"},
        {"arg": 4, "is": "transparency"},
    ],
    staging="immediate",
    primitives="ext1.rain_set_colour when running",
    psp={"difficulty": "trivial"},
    evidence=["84ee5e219b1e0fa0:779"],
)
cmd(
    "0x3d4",
    category="camera/screen effect",
    status="proven",
    meaning="Set a rain parameter (one value through 42c0720f56667ee3 mode 1; the other two zero).",
    parameters=[{"arg": 1, "is": "value (rain amount, presumably)"}],
    staging="immediate",
    primitives="42c0720f56667ee3 mode 1",
    psp={"difficulty": "trivial"},
    evidence=["84ee5e219b1e0fa0:794"],
)
cmd(
    "0x3d6",
    category="camera/screen effect",
    status="proven",
    meaning="Set the rain's per-stage value (ext1.rain_set_per_stage).",
    parameters=[{"arg": 1, "is": "value"}],
    staging="immediate",
    primitives="ext1.rain_set_per_stage",
    psp={"difficulty": "trivial"},
    evidence=["84ee5e219b1e0fa0:849"],
)
cmd(
    "0x3d8",
    category="camera/screen effect",
    status="proven",
    meaning="Set the rain layer's priority (16 + n).",
    parameters=[{"arg": 1, "is": "priority offset"}],
    staging="immediate",
    primitives="obj_set_priority",
    psp={"difficulty": "trivial"},
    evidence=["84ee5e219b1e0fa0:858"],
)

# ---- sprites (immediate) ---------------------------------------------------------------------

SPP = {
    "difficulty": "moderate",
    "technique": "sprite layer (32 slots, priorities 0..63): textures tiled when > 512 px "
    "(panoramas up to 11 766 px), GE alpha/scale/rotate",
}
cmd(
    "0x300",
    category="sprite/bust-shot",
    status="proven",
    meaning="Draw a sprite (0..31) at once with a fade-in of N ms: picture, optional mask picture, position, draw "
    "style, "
    "opacity, priority.",
    parameters=[
        {"arg": 1, "is": "sprite", "notes": "0..31"},
        {"arg": 2, "is": "picture"},
        {"arg": 3, "is": "mask picture or 0"},
        {"arg": 4, "is": "x"},
        {"arg": 5, "is": "y"},
        {"arg": 6, "is": "z"},
        {"arg": 7, "is": "unknown (origin x, presumably)"},
        {"arg": 8, "is": "unknown (origin y, presumably)"},
        {"arg": 9, "is": "angle, presumably", "units": "degrees"},
        {"arg": 10, "is": "flag (0/1)"},
        {"arg": 11, "is": "flag (0/1)"},
        {"arg": 12, "is": "draw style", "notes": "0..7"},
        {"arg": 13, "is": "opacity", "notes": "0..256"},
        {"arg": 14, "is": "priority", "notes": "0..63"},
        {"arg": 15, "is": "fade", "units": "ms"},
        {"arg": 16, "is": "wait"},
    ],
    staging="immediate",
    primitives="bmp_load, sprite_create, sprite_set_projected / sprite_set_mask, obj fade (sub_0114)",
    timing=DUR,
    psp=SPP,
    evidence=["76c05c2cc51479f7:130", "76c05c2cc51479f7:90 (sub_06a4)"],
)
cmd(
    "0x302",
    category="sprite/bust-shot",
    status="proven",
    meaning="Draw an animated sprite: a picture split into N animation patterns (bmp_clone_rect) played in a sequence "
    "style, with draw style, opacity and priority.",
    parameters="19 arguments (named by the handler's checks: sprite, picture, pattern count, sequence style, draw "
    "style, opacity, priority): traced as sprite, picture, pattern count (2), frame interval presumably "
    "(500 ms), sequence style (1), position, ..., fade ms",
    staging="immediate",
    primitives="as 0x300 plus a pattern animation controller",
    psp=SPP,
    evidence=["76c05c2cc51479f7:178"],
)
cmd(
    "0x306",
    category="sprite/bust-shot",
    status="proven",
    meaning="Remove a sprite with a fade-out of N ms.",
    parameters=[{"arg": 1, "is": "sprite"}, {"arg": 2, "is": "fade", "units": "ms"}, {"arg": 3, "is": "wait"}],
    staging="immediate",
    primitives="fade (sub_374b), slot freed",
    timing=DUR,
    psp={"difficulty": "easy"},
    evidence=["76c05c2cc51479f7:374"],
)
cmd(
    "0x308",
    category="sprite/bust-shot",
    status="proven",
    meaning="Move/rotate/fade a sprite to (x, y, z), angle and opacity over N ms with movement and rotation curves.",
    parameters=[
        {"arg": 1, "is": "sprite"},
        {"arg": 2, "is": "x"},
        {"arg": 3, "is": "y"},
        {"arg": 4, "is": "z"},
        {"arg": 5, "is": "angle"},
        {"arg": 6, "is": "opacity", "notes": "0..256"},
        {"arg": 7, "is": "movement curve", "notes": "0..15"},
        {"arg": 8, "is": "rotation curve", "notes": "0..15"},
        {"arg": 9, "is": "duration", "units": "ms"},
        {"arg": 10, "is": "wait"},
    ],
    staging="immediate",
    primitives="obj_set_param (65/128/129/130/143), obj_set_progress, path tween (sub_357c)",
    timing=DUR,
    psp=SPP,
    evidence=["76c05c2cc51479f7:427"],
)
cmd(
    "0x30c",
    category="sprite/bust-shot",
    status="proven",
    meaning="Scroll a sprite wider than the screen endlessly at a speed (panorama scroll).",
    parameters=[{"arg": 1, "is": "sprite"}, {"arg": 2, "is": "speed", "units": "px/s presumably"}],
    staging="immediate",
    primitives="scroll controller (sub_37cf), bmp_info width check",
    psp={"difficulty": "moderate", "technique": "tiled panorama strip scrolled by the GE (11 766 px pictures)"},
    evidence=["76c05c2cc51479f7:501"],
)
cmd(
    "0x30e",
    category="sprite/bust-shot",
    status="proven",
    meaning="Motion control: drive a sprite or bust-shot (0..62) through up to 16 keyframed motions (positions, "
    "opacity) "
    "in a sequence style.",
    parameters=[
        {"arg": 1, "is": "object", "notes": "0..62 (sprites, then bust-shots)"},
        {"arg": 2, "is": "motion count", "notes": "0..16"},
        {"arg": 3, "is": "keyframe array (coordinates, opacity per element)"},
        {"arg": 4, "is": "sequence style", "notes": "0..1"},
    ],
    staging="immediate",
    primitives="motion table filled for the motion manager (up to 4 at once)",
    psp={"difficulty": "moderate", "technique": "keyframe interpolation in the engine"},
    evidence=["76c05c2cc51479f7:523"],
)
cmd(
    "0x31f",
    category="sprite/bust-shot",
    status="proven",
    meaning="Wait for a sprite's running move/motion to finish (flag: interruptible), as 0x2df for sprites.",
    parameters=[{"arg": 1, "is": "sprite"}, {"arg": 2, "is": "interruptible"}],
    staging="waits",
    primitives="yield until idle",
    psp={"difficulty": "trivial"},
    evidence=["76c05c2cc51479f7:599"],
)
cmd(
    "0x320",
    category="debug",
    status="handler-only",
    meaning=(
        "Read a sprite's position into an array; returns 1 when the sprite exists (2e9216696d8447f0 position tool "
        "only)."
    ),
    parameters=[{"arg": 1, "is": "array"}, {"arg": 2, "is": "sprite"}],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "not ported"},
    evidence=["76c05c2cc51479f7:608"],
)

# ---- choices -------------------------------------------------------------------------------------

cmd(
    "0x164",
    category="system/flow/flags",
    status="proven",
    meaning="Reset the choice options' enabled/hidden masks before a choice (all options enabled).",
    parameters=[],
    staging="immediate",
    primitives="none (masks cleared)",
    psp={"difficulty": "trivial"},
    evidence=["8841e50a96ff1b7a:369"],
)
cmd(
    "0x16c",
    category="system/flow/flags",
    status="proven",
    meaning="Hide the message window while the next choice is shown (1) or keep it (0).",
    parameters=[{"arg": 1, "is": "hide", "notes": "0/1"}],
    staging="immediate",
    primitives="none (flag read by 0x168)",
    psp={"difficulty": "trivial"},
    evidence=["8841e50a96ff1b7a:762", "8841e50a96ff1b7a:427 (0x168 fades the window when set)"],
)
cmd(
    "0x168",
    category="system/flow/flags",
    status="proven",
    meaning="Show a choice of N picture buttons (each: picture, x, y, label for the backlog), wait for the player's "
    "click and return the option's index; saves a quick-return state and logs the choice.",
    parameters=[
        {"arg": 1, "is": "option count", "notes": "1..64"},
        {"arg": 2, "is": "option array (picture, x, y, label) x N"},
    ],
    staging="waits",
    primitives="86d9900af0b5c98f builds the button pictures, window_create + spr_panel_draw, obj_fade_ex (150 ms), "
    "spr_panel_create/start, a pop-event/cursor polling cycle, sub_obj_delete, fade out",
    timing="fades of 150 ms (config-gated); the wait is the player's",
    interactions=(
        "hides the message window when 0x16c(1); the result is also stored in local work 0 (8841e50a96ff1b7a sub_14dd)"
    ),
    psp={"difficulty": "moderate", "technique": "choice menu redrawn for 480x272 and the D-pad / Cross"},
    evidence=["8841e50a96ff1b7a:394", "8841e50a96ff1b7a:536 (sub_1be9: option layout)"],
)
cmd(
    "0x169",
    category="UI/menu-only",
    status="proven",
    meaning="The chapter ('viewpoint') selection menu of Main: 9 buttons enabled by global flags 230..238, with "
    "127b47c17f6fcc2d; "
    "returns the chosen chapter (a right-click returns to the title).",
    parameters=[],
    staging="waits",
    primitives="window + spr_panel as 0x168 with the SGScSlct pictures; bgm_play(127b47c17f6fcc2d)",
    psp={"difficulty": "moderate", "technique": "chapter menu screen"},
    evidence=["8841e50a96ff1b7a:573", "8841e50a96ff1b7a:724 (sub_24b8: flags 230+i)"],
)
