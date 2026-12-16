# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The judgements of the background, transition, bust-shot and shake commands."""

from typing import Any

from ._common import DUR, S0_RULE, S0_XFADE, Table

T = Table()
cmd = T.cmd

# ---- background / transitions ------------------------------------------------------------------

XF = (
    "the screen is snapshot, every sprite and bust-shot whose priority is below 32 (all of them with a scrolling "
    "background) is deleted and its record cleared (20248512667d12f9:49 sub_027d, :63 sub_0342); 0x280/0x281/0x284 "
    "then create the staged bust-shot set-ups at once at their end placement and level and drop every other staged "
    "change (:113 sub_06d6, :198 sub_0cff), 0x288/0x289 commit nothing and keep the staged changes (only :206 and "
    ":677 clear them); the new background is drawn and the frame blended from the snapshot over N ms ("
    "20248512667d12f9:211 sub_0dc7); particles and rain are removed (ruling W3-R20)"
)
cmd(
    "0x280",
    category="transition",
    status="proven",
    meaning="Change the background with a full-screen cross-fade of N ms; clears the sprites and bust-shots below "
    "priority 32 and creates the staged bust-shot set-ups in the same fade (other staged changes are dropped).",
    parameters=[{"arg": 1, "is": "background (data02xxx.arc)"}, {"arg": 2, "is": "fade", "units": "ms"}],
    staging="commit",
    primitives="snapshot_prio(130), bg_blend, obj_tween_full(..., ms, 250, ...), wait_time_key",
    timing="N ms with curve 250 (tween), " + DUR,
    interactions=XF,
    psp={"difficulty": "easy", "technique": S0_XFADE},
    evidence=["20248512667d12f9:528", "20248512667d12f9:211"],
)

cmd(
    "0x281",
    category="transition",
    status="proven",
    meaning="Change the background through a rule (mask) transition of N ms: the mask picture (map*) is inverted and "
    "the "
    "blend from the snapshot runs through it; clears the sprites and bust-shots below priority 32 and creates the "
    "staged bust-shot set-ups (other staged changes are dropped).",
    parameters=[
        {"arg": 1, "is": "background"},
        {"arg": 2, "is": "rule mask (data02xxx.arc, map*)"},
        {"arg": 3, "is": "masking mode", "notes": "0..15 (bg_blend softness/kind)"},
        {"arg": 4, "is": "progress curve", "notes": "0..15"},
        {"arg": 5, "is": "duration", "units": "ms"},
    ],
    staging="commit",
    primitives="bmp_load(mask), invert_gray, bg_blend(..., mask, mode, 256), obj_tween_full",
    timing="N ms, " + DUR,
    interactions=XF,
    psp={"difficulty": "easy", "technique": S0_RULE},
    evidence=["20248512667d12f9:537", "20248512667d12f9:211"],
)

cmd(
    "0x284",
    category="transition",
    status="proven",
    meaning="Change the background with a moving transition of N ms: mode 0/1 slide horizontally, 2/3 zoom through, "
    "4/5 spin (180 degrees), 6 page flip, 7/8 slide vertically; clears the sprites and bust-shots below priority 32 "
    "and creates the staged bust-shot set-ups (other staged changes are dropped).",
    parameters=[
        {"arg": 1, "is": "background"},
        {"arg": 2, "is": "mode", "notes": "0..8 (handler check) -> sub_0dc7 kinds 1..9"},
        {"arg": 3, "is": "duration", "units": "ms"},
    ],
    staging="commit",
    primitives="slide: bmp_create(2560|1920) + two blits + bg_blend + obj_tween_full; zoom/spin: "
    "bg_set_layers + bgl_set_curves/xform_delta, two half tweens; flip: bg_flip",
    timing="N ms (zoom/spin in two halves), " + DUR,
    interactions=XF,
    psp={
        "difficulty": "moderate",
        "technique": "the decompiled sites use mode 3 (the zoom-through in two halves: GE "
        "scale of the snapshot, then of the new picture) at most sites, mode 0 "
        "(horizontal slide: two textures offset) and mode 6 (page flip, "
        "bg_flip - its exact look to be read in OpenBGI) once each; two sites "
        "are token blocks",
    },
    evidence=["20248512667d12f9:549", "20248512667d12f9:211 (kinds 1..9)"],
)

cmd(
    "0x288",
    category="transition",
    status="proven",
    meaning="Clear the sprites and bust-shots below priority 32 with a full-screen cross-fade of N ms, background "
    "unchanged; staged bust-shot changes stay staged.",
    parameters=[{"arg": 1, "is": "fade", "units": "ms"}],
    staging="commit",
    primitives="the 0x280 machinery without a new picture (bmp 3791 cleared)",
    timing="N ms, " + DUR,
    interactions=XF,
    psp={"difficulty": "easy", "technique": S0_XFADE},
    evidence=["20248512667d12f9:559", "20248512667d12f9:211"],
)

cmd(
    "0x289",
    category="transition",
    status="proven",
    meaning="Clear the sprites and bust-shots below priority 32 through a rule (mask) transition of N ms, background "
    "unchanged; staged bust-shot changes stay staged.",
    parameters=[
        {"arg": 1, "is": "rule mask"},
        {"arg": 2, "is": "masking mode", "notes": "0..15"},
        {"arg": 3, "is": "progress curve", "notes": "0..15"},
        {"arg": 4, "is": "duration", "units": "ms"},
    ],
    staging="commit",
    primitives="invert_gray(mask), bg_blend with the mask, obj_tween_full",
    timing="N ms, " + DUR,
    interactions=XF,
    psp={"difficulty": "easy", "technique": S0_RULE},
    evidence=["20248512667d12f9:565", "20248512667d12f9:211"],
)

BGO = (
    "only the background layer changes: bust-shots and sprites stay as they are and staged changes are not committed "
    "(e015f21ba7b8b23e:42 sub_01f2)"
)
cmd(
    "0x240",
    category="background",
    status="proven",
    meaning="Change only the background layer with a cross-fade of N ms (characters and sprites stay).",
    parameters=[
        {"arg": 1, "is": "background"},
        {"arg": 2, "is": "fade", "units": "ms"},
        {"arg": 3, "is": "unread (popped)"},
    ],
    staging="immediate",
    primitives="bg_blend(new over old), obj_fade_ex(layer 0, ..., ms, 250)",
    timing=DUR,
    interactions=BGO,
    psp={"difficulty": "easy", "technique": "bg layer alpha fade (two bg textures in VRAM during the fade)"},
    evidence=["e015f21ba7b8b23e:114"],
)

cmd(
    "0x241",
    category="background",
    status="proven",
    meaning="Change only the background layer through a rule mask over N ms (characters and sprites stay).",
    parameters=[
        {"arg": 1, "is": "background"},
        {"arg": 2, "is": "rule mask"},
        {"arg": 3, "is": "masking mode", "notes": "0..15"},
        {"arg": 4, "is": "duration", "units": "ms"},
        {"arg": 5, "is": "unread (popped)"},
    ],
    staging="immediate",
    primitives="invert_gray(mask), bg_blend with mask, obj_fade_ex",
    timing=DUR,
    interactions=BGO,
    psp={"difficulty": "easy", "technique": S0_RULE + " (applied to the bg layer only)"},
    evidence=["e015f21ba7b8b23e:124"],
)

cmd(
    "0x242",
    category="background",
    status="proven",
    meaning="Change only the background layer to an image of a given format - format 1 is a BF_Movie frame sequence "
    "(seq_load / seq_decode: an animated background) - optionally through a rule mask.",
    parameters=[
        {"arg": 1, "is": "image name"},
        {"arg": 2, "is": "image format", "notes": "0..4"},
        {"arg": 3, "is": "rule mask or 0"},
        {"arg": 4, "is": "masking mode"},
        {"arg": 5, "is": "duration", "units": "ms"},
        {"arg": 6, "is": "unread"},
    ],
    staging="immediate",
    primitives="seq_load(BF_Movie), bmp_create, seq_decode per frame, bg_blend, fade",
    interactions=BGO,
    psp={
        "difficulty": "moderate",
        "technique": "a full-screen BF_Movie loop: pre-converted to a video stream or a "
        "palettised frame sequence (PLAN: two BF_Movie animations)",
    },
    evidence=["e015f21ba7b8b23e:136"],
)

cmd(
    "0x248",
    category="camera/screen effect",
    status="proven",
    meaning="Pan the background (camera move) from one offset to another while its darkness goes from an initial to a "
    "target level, over N ms; optionally loads a new background first; mode flag selects the layered (scaled) path.",
    parameters=[
        {"arg": 1, "is": "background or 0 (keep)"},
        {"arg": 2, "is": "start x"},
        {"arg": 3, "is": "start y"},
        {"arg": 4, "is": "initial darkness", "notes": "0..256"},
        {"arg": 5, "is": "end x"},
        {"arg": 6, "is": "end y"},
        {"arg": 7, "is": "target darkness", "notes": "0..256"},
        {"arg": 8, "is": "movement curve", "notes": "0..15"},
        {"arg": 9, "is": "layered path flag"},
        {"arg": 10, "is": "duration", "units": "ms"},
        {"arg": 11, "is": "wait"},
    ],
    staging="immediate",
    primitives="bg_blend(offset, darkness) + tween (sub_2cde), or bg_set_layers + sub_2d4f",
    timing=DUR,
    psp={
        "difficulty": "moderate",
        "technique": "camera pan over the (tiled) background + colour modulation; fits the 16:9 frame + camera design",
    },
    evidence=["e015f21ba7b8b23e:210"],
)

cmd(
    "0x24c",
    category="camera/screen effect",
    status="proven",
    meaning="Zoom the camera onto a rectangle of the background (x, y, source width/height) with a darkness level, "
    "over "
    "N ms (movement and scaling curves).",
    parameters=[
        {"arg": 1, "is": "x"},
        {"arg": 2, "is": "y"},
        {"arg": 3, "is": "source width", "notes": "2..65536 (handler)"},
        {"arg": 4, "is": "source height"},
        {"arg": 5, "is": "unknown (passed to sub_0f0a as p7)"},
        {"arg": 6, "is": "darkness", "notes": "0..256"},
        {"arg": 7, "is": "movement curve"},
        {"arg": 8, "is": "scaling curve"},
        {"arg": 9, "is": "duration", "units": "ms"},
        {"arg": 10, "is": "wait"},
    ],
    staging="immediate",
    primitives="bg_set_layers, bgl_set_curves, bgl_set_centre_delta, bgl_set_xform_delta, tween",
    timing=DUR,
    psp={
        "difficulty": "moderate",
        "technique": "GE-scaled background (bilinear) under the camera; "
        "zoomed regions of a 1280x960 picture need its tiles",
    },
    evidence=["e015f21ba7b8b23e:293", "e015f21ba7b8b23e:274 (sub_0f0a)"],
)

# ---- bust-shots (staged) -----------------------------------------------------------------------

ST = (
    "staged: recorded in the slot's change table (20248512667d12f9:1643 sub_5cef); with the last argument 1 all "
    "staged slots are run by 986a81d9438ab4d2 threads at once and waited for (20248512667d12f9:630 sub_2408(1));"
    " otherwise they wait "
    "for 0x2dc, or a screen transition with a new background (0x280/0x281/0x284), which creates the staged set-ups "
    "inside its snapshot and drops the other changes (0x288/0x289 keep them staged)"
)
# the form of a set-up (0x2c0) and a reposition (0x2c4), from the game's procedures (ruling W3-R1; render.md section 2)
SLOT_FORM = (
    "at the commit the slot's 986a81d9438ab4d2 thread compares the change with the slot's committed state, copied when"
    " the "
    "change was staged (20248512667d12f9:1643 sub_5cef): when the slot shows a picture whose position equals both "
    "the new end and start positions and whose angle, draw style and priority are unchanged (986a81d9438ab4d2:39 "
    "sub_011f), the cross-fade procedure of 0x2c2 runs (986a81d9438ab4d2:153 sub_0b72); otherwise the new picture is "
    "a new sprite created at the start position, transparent, moved to the end position on curve 5 while its level "
    "reaches the target, and a shown old sprite stays where it is and fades to transparent over the same duration, "
    "linearly, then is deleted (engine object parameter 0x8100 is set to -1 on it first; with zero duration it is "
    "hidden at once) (986a81d9438ab4d2:28 sub_011f); the committed state changes only at a commit: a set-up sets it, "
    "a reposition, a move or a picture change changes it only on a shown slot, a take-off clears it "
    "(20248512667d12f9:686 sub_26c4, :721 sub_2931, :726 sub_296e, :754 sub_2b50); a full-screen transition frees "
    "every slot below priority 32, which is every slot in this game (20248512667d12f9:49 sub_027d, :63 sub_0342), "
    "and one with a new background creates the staged set-ups at once at their end placement and level, on the empty "
    "slot (:113 sub_06d6; ruling W3-R20); a new session clears every slot (18dafea23bd409cb:132); otherwise a slot "
    "keeps its picture across scenario files"
)
BSPSP = {
    "difficulty": "moderate",
    "technique": "bust-shot layer: whole-sprite textures (tiled when > 512 px), "
    "perspective z as scale, per-slot alpha; cross-fades of whole sprites",
}
cmd(
    "0x2c0",
    category="sprite/bust-shot",
    status="proven",
    meaning="Set up a bust-shot slot completely: picture, position (x, y, z), optional separate start position (slide "
    "in), "
    "origin, draw style, priority; shown over N ms.",
    parameters=[
        {"arg": 1, "is": "slot", "notes": "0..30"},
        {"arg": 2, "is": "picture (data02xxx.arc)"},
        {"arg": 3, "is": "x"},
        {"arg": 4, "is": "y"},
        {"arg": 5, "is": "z (depth: < 0 nearer and larger)"},
        {"arg": 6, "is": "separate start position flag"},
        {"arg": 7, "is": "start x"},
        {"arg": 8, "is": "start y"},
        {"arg": 9, "is": "start z"},
        {
            "arg": 10,
            "is": "image origin x",
            "notes": "staged field +60, paired with the origin y in 986a81d9438ab4d2's sub_3bff",
        },
        {"arg": 11, "is": "image origin y", "notes": "-960..0 (handler)"},
        {
            "arg": 12,
            "is": "angle",
            "units": "degrees",
            "notes": "staged field +68, passed to sprite_set_projected as the rotation (986a81d9438ab4d2:92)",
        },
        {"arg": 13, "is": "draw style", "notes": "0..7"},
        {"arg": 14, "is": "priority", "notes": "0..31"},
        {"arg": 15, "is": "duration", "units": "ms"},
        {"arg": 16, "is": "commit now and wait", "notes": "0/1"},
    ],
    staging="staged",
    primitives="file_exists, gname_add (seen registry); at the commit: 986a81d9438ab4d2 thread per slot: bmp_load, "
    "sprite_set_projected, obj_path over N ms",
    timing="N ms on the 986a81d9438ab4d2 thread, " + DUR,
    interactions=ST + "; " + SLOT_FORM,
    psp=BSPSP,
    evidence=["20248512667d12f9:808", "986a81d9438ab4d2:28", "20248512667d12f9:630"],
)

cmd(
    "0x2c2",
    category="sprite/bust-shot",
    status="proven",
    meaning="Change a bust-shot slot's picture (0 keeps it) and move it to (x, y, z) over N ms.",
    parameters=[
        {"arg": 1, "is": "slot", "notes": "0..30"},
        {"arg": 2, "is": "picture or 0"},
        {"arg": 3, "is": "x"},
        {"arg": 4, "is": "y"},
        {"arg": 5, "is": "z"},
        {"arg": 6, "is": "angle", "units": "degrees", "notes": "staged field +68"},
        {"arg": 7, "is": "duration", "units": "ms"},
        {"arg": 8, "is": "commit now and wait"},
    ],
    staging="staged",
    primitives="as 0x2c0 (mode 2: cross-fade of old and new picture while moving)",
    timing="N ms, " + DUR,
    interactions=ST,
    psp=BSPSP,
    evidence=["20248512667d12f9:879"],
)

cmd(
    "0x2c4",
    category="sprite/bust-shot",
    status="proven",
    meaning="Change a bust-shot slot's picture (0 keeps it) and set its position to (x, y, z), keeping its draw style "
    "and priority (mode 1: start = end position, i.e. no slide).",
    parameters=[
        {"arg": 1, "is": "slot"},
        {"arg": 2, "is": "picture or 0"},
        {"arg": 3, "is": "x"},
        {"arg": 4, "is": "y"},
        {"arg": 5, "is": "z"},
        {"arg": 6, "is": "angle", "units": "degrees", "notes": "staged field +68"},
        {"arg": 7, "is": "duration", "units": "ms"},
        {"arg": 8, "is": "commit now and wait"},
    ],
    staging="staged",
    primitives="as 0x2c0 (mode 1)",
    interactions=ST
    + "; on a slot that shows nothing the procedure does nothing (986a81d9438ab4d2:143 sub_0b20); else it is 0x2c0's "
    "procedure with start = end position and the slot's own draw style and priority (20248512667d12f9:952); "
    + SLOT_FORM,
    psp=BSPSP,
    evidence=["20248512667d12f9:934", "986a81d9438ab4d2:143"],
)

cmd(
    "0x2c6",
    category="sprite/bust-shot",
    status="proven",
    meaning="Change the picture (expression/pose) of a bust-shot slot with a cross-fade of N ms, keeping position and "
    "style.",
    parameters=[
        {"arg": 1, "is": "slot", "notes": "0..30"},
        {"arg": 2, "is": "picture"},
        {"arg": 3, "is": "fade", "units": "ms", "notes": "negative values occur (meaning not established)"},
        {"arg": 4, "is": "commit now and wait"},
    ],
    staging="staged",
    primitives="at the commit: e8937c67f29cb361 spawns 986a81d9438ab4d2: bmp_load, old + new composed in one projected "
    "sprite, obj_path blend over N ms, then the new picture alone",
    timing="N ms, " + DUR,
    interactions=ST,
    psp={
        "difficulty": "moderate",
        "technique": "whole-sprite cross-fade of two textures (no lip/eye animation in this copy)",
    },
    evidence=["20248512667d12f9:989"],
)

cmd(
    "0x2c8",
    category="sprite/bust-shot",
    status="proven",
    meaning="Take a bust-shot slot off over N ms: it fades to fully transparent and is deleted at the end, in place "
    "(mode 0) or while it moves to x, y, z and an angle (mode 1).",
    parameters=[
        {"arg": 1, "is": "slot"},
        {
            "arg": 2,
            "is": "mode",
            "notes": "0 take off in place, 1 take off moving to (x, y, z, angle); deleted in both",
        },
        {"arg": 3, "is": "x"},
        {"arg": 4, "is": "y"},
        {"arg": 5, "is": "z"},
        {"arg": 6, "is": "angle", "units": "degrees", "notes": "staged field +68"},
        {"arg": 7, "is": "duration", "units": "ms"},
        {"arg": 8, "is": "commit now and wait"},
    ],
    staging="staged",
    primitives="at the commit: obj_path (4 keys; path curve 4, rotation curve 1) and a linear level fade to "
    "transparent over N ms; then sprite_delete, bmp_free in both modes",
    timing="N ms, " + DUR,
    interactions=ST,
    psp=BSPSP,
    evidence=["20248512667d12f9:1026", "docs/design/analysis/A-8.md section 2.2 (3 traced take-offs)"],
)

cmd(
    "0x2ca",
    category="sprite/bust-shot",
    status="proven",
    meaning="Scale a bust-shot slot to a ratio (125..160000 = 1.25 % .. 1600 %, /10000) over N ms.",
    parameters=[
        {"arg": 1, "is": "slot"},
        {"arg": 2, "is": "ratio", "notes": "x/10000"},
        {"arg": 3, "is": "duration", "units": "ms"},
        {"arg": 4, "is": "commit now and wait"},
    ],
    staging="staged",
    primitives="mode 3 change (obj scale along obj_path)",
    interactions=ST,
    psp={"difficulty": "easy", "technique": "GE sprite scale"},
    evidence=["20248512667d12f9:1070"],
)

cmd(
    "0x2dc",
    category="sprite/bust-shot",
    status="proven",
    meaning="Commit all staged bust-shot changes now (run together by 986a81d9438ab4d2 threads); 1 waits for them to "
    "finish, 0 returns.",
    parameters=[{"arg": 1, "is": "wait", "notes": "0/1"}],
    staging="commit",
    primitives="sub_2408: copies the staged table to the controllers, spawns 2e1150511481a2d0 for a staged window "
    "change",
    interactions="0x2df waits for one slot later",
    psp={"difficulty": "easy", "technique": "flush the staged list"},
    evidence=["20248512667d12f9:1197", "20248512667d12f9:630"],
)

cmd(
    "0x2df",
    category="sprite/bust-shot",
    status="proven",
    meaning="Wait for a bust-shot slot's running change to finish (flag 1: a click or skip may end the wait).",
    parameters=[{"arg": 1, "is": "slot", "notes": "0..31"}, {"arg": 2, "is": "interruptible", "notes": "0/1"}],
    staging="waits",
    primitives="sub_5b9e -> sub_5af4 / sub_5b3d (yield until the controller is idle)",
    psp={"difficulty": "trivial"},
    evidence=["20248512667d12f9:1203", "20248512667d12f9:1604"],
)

cmd(
    "0x2f8",
    category="sprite/bust-shot",
    status="proven",
    meaning="Set the target transparency of the next staged change of a bust-shot slot (one-shot): the change brings "
    "the slot's level linearly to it (a new sprite from fully transparent) and the commit keeps it as the slot's "
    "level; without it a change targets the slot's own level (0, opaque, on an empty slot).",
    parameters=[
        {"arg": 1, "is": "slot"},
        {"arg": 2, "is": "target transparency", "notes": "0 opaque .. 256 transparent (the game's level)"},
    ],
    staging="staged",
    primitives="none (a per-slot value read once and cleared by sub_5cef)",
    psp={"difficulty": "trivial", "technique": "the opacity of the next bust-shot op (its complement)"},
    evidence=[
        "20248512667d12f9:1310",
        "20248512667d12f9:1668 (sub_5cef: the target, cleared once read)",
        "986a81d9438ab4d2:85, :107, :228, :268 (the level brought to the target)",
        "20248512667d12f9:710, :737, :751 (the commit keeps it)",
    ],
)

cmd(
    "0x2e0",
    category="debug",
    status="handler-only",
    meaning="Read a bust-shot slot's position (x, y, z) into an array; returns 1 when the slot is in use (the "
    "position-checking tool 2e9216696d8447f0 only).",
    parameters=[{"arg": 1, "is": "array (pointer)"}, {"arg": 2, "is": "slot"}],
    staging="immediate",
    primitives="none",
    psp={"difficulty": "not ported", "technique": "developer tool"},
    evidence=["20248512667d12f9:1212"],
)

# ---- shakes / quakes ---------------------------------------------------------------------------

SH = (
    "the shake runs on the motion manager (sub_0526, 84ee5e219b1e0fa0:97): offsets per frame from speed, strength, "
    "damping, direction and count; wait flag waits for it"
)
SHPSP = {"difficulty": "easy", "technique": "per-frame offsets of the layer (camera-independent)"}
SHP: list[dict[str, Any]] = [
    {"arg": 1, "is": "speed", "notes": "0..256"},
    {"arg": 2, "is": "strength", "notes": "-400..400"},
    {"arg": 3, "is": "damping", "notes": "0..100 %"},
    {"arg": 4, "is": "direction"},
    {"arg": 5, "is": "count", "notes": "0..10000"},
    {"arg": 6, "is": "wait"},
]
cmd(
    "0x230",
    category="camera/screen effect",
    status="proven",
    meaning="Shake the whole scene: every sprite, every bust-shot and the background, with the same parameters.",
    parameters=SHP,
    staging="immediate",
    primitives="per-object shake controllers (obj_set_offset per frame)",
    interactions=SH,
    psp=SHPSP,
    evidence=["84ee5e219b1e0fa0:129"],
)
cmd(
    "0x232",
    category="camera/screen effect",
    status="proven",
    meaning="Shake the message window group.",
    parameters=SHP,
    staging="immediate",
    primitives="shake of object 79 (window group)",
    interactions=SH,
    psp=SHPSP,
    evidence=["84ee5e219b1e0fa0:187"],
)
cmd(
    "0x233",
    category="camera/screen effect",
    status="proven",
    meaning="Stop the message window's shake, settling over N ms.",
    parameters=[{"arg": 1, "is": "settle", "units": "ms"}, {"arg": 2, "is": "wait"}],
    staging="immediate",
    primitives="sub_06e6 on object 79",
    psp=SHPSP,
    evidence=["84ee5e219b1e0fa0:200"],
)
cmd(
    "0x236",
    category="sprite/bust-shot",
    status="proven",
    meaning="Shake one bust-shot slot.",
    parameters=[{"arg": 1, "is": "slot"}] + [dict(a, arg=a["arg"] + 1) for a in SHP],
    staging="immediate",
    primitives="shake controller on the slot's sprite",
    interactions=SH,
    psp=SHPSP,
    evidence=["84ee5e219b1e0fa0:227"],
)
cmd(
    "0x237",
    category="sprite/bust-shot",
    status="proven",
    meaning="Stop a bust-shot slot's shake, settling over N ms.",
    parameters=[{"arg": 1, "is": "slot"}, {"arg": 2, "is": "settle", "units": "ms"}, {"arg": 3, "is": "wait"}],
    staging="immediate",
    primitives="sub_06e6 on the slot",
    psp=SHPSP,
    evidence=["84ee5e219b1e0fa0:241"],
)
cmd(
    "0x238",
    category="sprite/bust-shot",
    status="proven",
    meaning="Shake one sprite (0..31).",
    parameters=[{"arg": 1, "is": "sprite"}] + [dict(a, arg=a["arg"] + 1) for a in SHP],
    staging="immediate",
    primitives="shake controller on the sprite",
    interactions=SH,
    psp=SHPSP,
    evidence=["84ee5e219b1e0fa0:251"],
)
cmd(
    "0x23c",
    category="sprite/bust-shot",
    status="proven",
    meaning="Sway a sprite in a wave (period, amplitude, speed; /10000), starting over N ms.",
    parameters=[
        {"arg": 1, "is": "sprite"},
        {"arg": 2, "is": "period", "notes": "1..3840"},
        {"arg": 3, "is": "amplitude", "notes": "x/10000"},
        {"arg": 4, "is": "speed", "notes": "x/10000"},
        {"arg": 5, "is": "ramp", "units": "ms"},
    ],
    staging="immediate",
    primitives="sub_4eeb wave controller",
    psp={
        "difficulty": "easy",
        "technique": "per-frame sine offset (or a strip mesh for a wavy picture, see the evidence)",
    },
    evidence=["84ee5e219b1e0fa0:275", "84ee5e219b1e0fa0:1461 (sub_4eeb)"],
)
cmd(
    "0x23d",
    category="sprite/bust-shot",
    status="proven",
    meaning="Sway a bust-shot slot in a wave (period, amplitude, speed), starting over N ms.",
    parameters=[
        {"arg": 1, "is": "slot"},
        {"arg": 2, "is": "period"},
        {"arg": 3, "is": "amplitude"},
        {"arg": 4, "is": "speed"},
        {"arg": 5, "is": "ramp", "units": "ms"},
    ],
    staging="immediate",
    primitives="sub_4eeb wave controller",
    psp={"difficulty": "easy", "technique": "as 0x23c"},
    evidence=["84ee5e219b1e0fa0:294"],
)
cmd(
    "0x3f0",
    category="camera/screen effect",
    status="proven",
    meaning="Quake the screen (the engine's window quake): direction 0..3, strength, period, count, damping.",
    parameters=[
        {"arg": 1, "is": "direction", "notes": "0..3"},
        {"arg": 2, "is": "strength", "notes": "1..800"},
        {"arg": 3, "is": "period", "notes": "1..120"},
        {"arg": 4, "is": "count", "notes": "1..200"},
        {"arg": 5, "is": "damping", "notes": "0..100"},
    ],
    staging="waits",
    primitives="wait_time_key(50), ext0.quake(dir, strength, period, count, damping, 62, skippable)",
    psp={"difficulty": "easy", "technique": "whole-frame offset (camera shake)"},
    evidence=["84ee5e219b1e0fa0:876", "84ee5e219b1e0fa0:867 (sub_337e)"],
)
cmd(
    "0x3f1",
    category="camera/screen effect",
    status="proven",
    meaning="Quake the screen with a preset: direction 0..3 chooses period/count/damping, strength 0..3 the amplitude "
    "(100/200/300/400).",
    parameters=[{"arg": 1, "is": "direction", "notes": "0..3"}, {"arg": 2, "is": "strength preset", "notes": "0..3"}],
    staging="waits",
    primitives="ext0.quake with the preset table",
    psp={"difficulty": "easy", "technique": "whole-frame offset"},
    evidence=["84ee5e219b1e0fa0:888"],
)
