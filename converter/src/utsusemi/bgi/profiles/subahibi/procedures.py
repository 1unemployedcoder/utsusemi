# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Constants of the game's own procedures the lowering turns into op operands (decision D6 of wave 3, ADR-0019:
BGI constants become data, never runtime constants). Read from the game's system programs as the census
decompiles them (game behaviour, not GPL code; cited as program:line relative to the census folder).

The zoom-through of the moving transition (0x284 mode 3, sub_0dc7 at 20248512667d12f9:370-388):
each half sets the background layers up at scale 0x10000 (`bg_set_layers`, the snapshot's layer first, then
the new scene's), names the layer curves (`bgl_set_curves(0, 0, 2)`: angle curve 0, scale curve 2) and the
transform delta (`bgl_set_xform_delta(0, 0, 640 << 16, 640 << 16)`: no rotation, the scale grows by 640 on
both axes), and runs the progress over half the duration: forward for the snapshot, backward for the new
scene. The scale at the turn is therefore the start scale plus the delta, 641 in 16.16 (analysis note A-8
section 2.3 sampled it near 640x; section 3.4: the layer scale eased in its reciprocal by the scale curve)."""

from dataclasses import dataclass
from fractions import Fraction

from ....gen.formats import SCRIPT_HEADER_AUTO_TABLE_ENTRIES

ZOOM_THROUGH_CURVE = 2  # bgl_set_curves(0, 0, 2) (20248512667d12f9:373, :382)
ZOOM_THROUGH_TURN_SCALE = 0x10000 + (640 << 16)  # start 0x10000 (:370) + delta 640 << 16 (:375, :384)

# The effect brackets (ruling W3-R15 (1)): these commands' procedures wait a fixed time before they start their effect
# and again after it (or after its wait), `wait_time_key(t)` with t = 5 ms when the effect's time (after the duration
# filter: skip mode and the effect gate give 0) is positive, else 0. The lowering emits PAUSE of those 5 ms (a timed
# wait on the virtual clock, model A of ruling W3-R21) before the command's ops and after them (its WAIT_FX included)
# where the effect's time is positive.
BRACKET_WAIT_MS = 5


EFFECT_BRACKETS = {
    0x240: "e015f21ba7b8b23e:89-91 (sub_01f2)",
    0x241: "e015f21ba7b8b23e:89-91 (sub_01f2)",
    0x242: "e015f21ba7b8b23e:89-91 (sub_01f2)",
    0x280: "20248512667d12f9:335-338 (sub_0dc7)",
    0x281: "20248512667d12f9:335-338 (sub_0dc7)",
    0x284: "20248512667d12f9:376-387 (sub_0dc7, each half)",
    0x288: "20248512667d12f9:335-338 (sub_0dc7)",
    0x289: "20248512667d12f9:335-338 (sub_0dc7)",
    0x340: "84ee5e219b1e0fa0:327-330 (sub_13ef)",
    0x350: "84ee5e219b1e0fa0:375-378 (sub_1648)",
    0x351: "84ee5e219b1e0fa0:375-378 (sub_1648)",
}
# The removals of the blur (0x348, sub_1584, 84ee5e219b1e0fa0:348-356), of the magnify or diffusion effector (0x358,
# sub_1dee, :485-493) and of the filter (0x388, sub_2183, :541-549) wait their fixed time before and after their layer
# fade only inside their test that the layer exists (:352, :489, :545): a removal of a layer a transition deleted or
# none showed waits nothing. Their *_OFF op holds the two waits as its `lead` and `tail` (BRACKET_WAIT_MS where the
# time is positive), only on a shown layer, and its fade itself (ruling W3-R61), instead of a PAUSE on every path
# (`lower_commands`).

# The full-screen transitions (sub_0dc7) take their snapshot, which frees the background's frame sequence (census
# 20248512667d12f9:218-224; ruling W3-R60), and hand their frees to the animation queue, holding a hand-off
# yield and more while those animations run (:226-252), all before their first fixed wait (:335): that wait is their
# COMMIT_*'s `lead`, after the frees' yields, and the snapshot its op's virtual start. A PAUSE before the commit ran the
# wait before the frees' yields: where their first pass presented, the tween started its 5 ms early (the two auto
# traces of (4da46bf73c82de74, 0x5fe4): the next commands a frame early)
TRANSITION_LEADS = frozenset({0x280, 0x281, 0x284, 0x288, 0x289})

# The message window's own procedures (ruling W3-R16), a99abe5292620a89. The hide (sub_22d2, :622-648,
# 0x151 through sub_23d8 with 150 ms, 0x153 with its argument) acts only on a shown window: it hands the change to the
# driver thread (sub_07e6 through *0x1330c, :625; b566d4fa0f3a2c1c: a yield loop until the driver's frame counter
# moves), then fades over the time (sub_420c, :1290-1318: 4 ms ticks, the duration filter making it 0 in skip mode and
# under the effect gate) and closes with a one-frame wait (:1316). The show (sub_2199, :586-609; 0x150 / the message
# procedure through sub_229b with 150 ms, :132; 0x152 with its argument) acts only on a hidden window: the same fade and
# closing wait, then the same hand-off (:600). The closing wait is one frame yield (wait_time_key(1000 / 0), the next
# boundary); a hand-off is the procedure's one wait for the icon panel's thread (b566d4fa0f3a2c1c:226-245), one frame
# (ruling W3-R23: the frames beyond it the reference's thread order takes are the hand-off-phase adaptation, measured
# per event and taken out of its clock: on the auto traces a hide's mostly took two frames, a show's one). A style
# change (0x158, sub_2756, :711-735) first hides a shown window (:714) and then hands the new layout to the same thread
# (sub_0790 through *0x13308, :717: one frame); the same style does nothing.
WINDOW_FADE_MS = 150  # sub_23d8 (:649-652), sub_229b (:611-614)
# The fade loop (sub_420c, :1290-1318) counts 4 ms ticks (:1294) of the fade's time, at least one (:1295-1296), from
# the time it starts (:1298-1299), and yields a frame between its checks: it ends at the first frame at or after its
# start plus those whole ticks (the window reaches its end level at the last tick, :1311). The lowering gives the op
# the ticks' time, so the runtime's polled fade needs no constant of the original (script.md section 5, W3-R22).
WINDOW_TICK_MS = 4


def window_fade_ms(ms: int) -> int:
    """A window fade's operand: the whole 4 ms ticks of `ms` the fade loop counts, at least one."""
    return WINDOW_TICK_MS * max(1, ms // WINDOW_TICK_MS)


WINDOW_HIDE_LEAD = 1  # the hand-off before the fade (:625)
WINDOW_HIDE_TAIL = 1  # the closing wait (:1316)
WINDOW_SHOW_LEAD = 0
WINDOW_SHOW_TAIL = 1 + 1  # the closing wait (:1316), then the hand-off (:600)
# A choice while the setting of 0x16c is on (sub_14dd, 8841e50a96ff1b7a:427-433; the setting is user data +360,
# 8841e50a96ff1b7a:762-765, cleared for a new session at 18dafea23bd409cb:113): a 5 ms wait, the window object's fade to
# transparent over 150 ms when the window is shown, else 0 (:428; sub_27fd, :791-796, zeroes it when the config's
# screen effects are off), a 5 ms wait, then the window is marked faded (*1248, :432), before the choice shows a
# hidden window (:434) without touching that mark (it is inside the choice, *1376 set at :416). The message
# procedure's next show outside a choice brings it back (sub_2199, a99abe5292620a89:586-609): a hidden window is made
# opaque at once (:589-591), a shown one fades back over 150 ms between two 5 ms waits (:603-608). The fades are the
# engine's fade primitive (obj_fade_ex), which blocks until its own time: timed waits (ruling W3-R23).
# Before it, the choice saves the game (the save it makes at every choice): it yields a pass of the threads
# (sub_015e, :426, :35) before it takes the snapshot for the save's thumbnail, and the engine encodes the save in
# another (sub_26f9, :37, :767-775; 18dafea23bd409cb:20, dcfs_encode_async): in the traces each a 2 ms pass that
# presents nothing, or a frame where the pass presents (every pass, where something else presents in each), 34 of 34
# (ruling W3-R57).
CHOICE_OPEN_YIELDS = 2
CHOICE_FADE_MS = 150
CHOICE_FADE_LEAD_MS = 5  # :429
CHOICE_FADE_TAIL_MS = 5  # :431
# Then the choice's own options window (sub_14dd, ruling W3-R57): created transparent (:462-469), a 5 ms wait (:481),
# its fade in over 150 ms (:480, :482; sub_27fd zeroes it when the config's screen effects are off), a 5 ms wait
# (:483), and its panel waits for the input (:485-497). After the input the panel is deleted (:499), a 120 ms wait
# (:502), a 5 ms wait, the window's fade out over 150 ms, a 5 ms wait (:503-506), the window deleted (:511) with no
# present of its own, the message window's page and name plate cleared (sub_00a7, :517, :17-32; in the ADV style the
# plate's clear presents, a99abe5292620a89:49-56), then the hand-off to the icon panel's thread (*0x1330c, sub_07e6,
# :527, b566d4fa0f3a2c1c:236-245): its first pass presents the plate's clear in ADV and nothing in NVL, and the icon
# panel's thread presents its panel anew in the next (e3dd504bb9e48c4b:49-61): from the deletion to the next command the
# traces cross two frame boundaries in all 33 ADV closes and one in the one NVL close. The waits are the engine's timed
# wait with these times as they are (no duration filter, *0x13300, and the procedure has turned the game's skip mode off
# first, :424), so skip mode holds them as it holds the fades (the engine's fade primitive: timed, ruling W3-R23).
CHOICE_OPTIONS_FADE_MS = 150  # :480 (in), :503 (out)
CHOICE_OPTIONS_LEAD_MS = 5  # :481 (in), :504 (out)
CHOICE_OPTIONS_TAIL_MS = 5  # :483 (in), :506 (out)
CHOICE_CLOSE_HOLD_MS = 120  # :502
CHOICE_CLOSE_TAIL = 1  # :527
WINDOW_UNFADE_MS = 150  # sub_2aa8(150), :604
WINDOW_UNFADE_LEAD_MS = 5  # :605
WINDOW_UNFADE_TAIL_MS = 5  # :607
WINDOW_STYLE_HOLD = 1  # the layout's hand-off (:717)
# The message procedure's own show (sub_083b through sub_229b, :129-132) is this show with its own tail
# (WINDOW_SHOW_TAIL: the closing wait and the hand-off, ruling W3-R28 S2), in skip mode too; after it the message's
# step presents nothing more, so its first typing poll passes within the show's last frame, and in the ADV style the
# name plate's frame comes first where the message opens its backlog line or shows another speaker (the runtime's
# message handling, script.md section 6, ruling W3-R46).
# The message window's button bar (0x15e, sub_29a6, a99abe5292620a89:772-783; ruling W3-R17), which the PSP's window
# does not have: only when the argument's truth differs from the bar bit (user data +336, 1 for a new game,
# 18dafea23bd409cb:107) the bit takes it, then a 5 ms wait (:778), the bar's fade over 150 ms if the window is shown,
# else 0 (:776; sub_2aa8, :793-798, zeroes it when the config's screen effects are off; skip mode does not), a 5 ms wait
# (:780). The fade is the engine's fade primitive (obj_fade_ex), which blocks until its own time: a timed wait like the
# two others (ruling W3-R23; the frames the reference's call ran past its time are the primitive-overrun adaptation's).
WINDOW_BAR_FADE_MS = 150
WINDOW_BAR_LEAD_MS = 5  # the 5 ms wait (:778)
WINDOW_BAR_TAIL_MS = 5  # the 5 ms wait (:780)
# The procedures that hide the window first, whatever they do then (each calls 0x151's handler on entry).
WINDOW_HIDERS = {
    0x240: "e015f21ba7b8b23e:43 (sub_01f2)",
    0x241: "e015f21ba7b8b23e:43 (sub_01f2)",
    0x242: "e015f21ba7b8b23e:43 (sub_01f2)",
    0x248: "e015f21ba7b8b23e:223 (sub_0b23)",
    0x24C: "e015f21ba7b8b23e:305 (sub_10ef)",
    0x280: "20248512667d12f9:217 (sub_0dc7)",
    0x281: "20248512667d12f9:217 (sub_0dc7)",
    0x284: "20248512667d12f9:217 (sub_0dc7)",
    0x288: "20248512667d12f9:217 (sub_0dc7)",
    0x289: "20248512667d12f9:217 (sub_0dc7)",
    0x340: "84ee5e219b1e0fa0:318 (sub_13ef)",
    0x348: "84ee5e219b1e0fa0:351 (sub_1584)",
    0x350: "84ee5e219b1e0fa0:366 (sub_1648)",
    0x351: "84ee5e219b1e0fa0:366 (sub_1648)",
    0x358: "84ee5e219b1e0fa0:488 (sub_1dee)",
    0x380: "84ee5e219b1e0fa0:504 (sub_1eb7)",
    0x388: "84ee5e219b1e0fa0:544 (sub_2183)",
    0x390: "84ee5e219b1e0fa0:504 (sub_1eb7)",
    0x391: "84ee5e219b1e0fa0:504 (sub_1eb7)",
    0x392: "84ee5e219b1e0fa0:504 (sub_1eb7)",
    0x393: "84ee5e219b1e0fa0:504 (sub_1eb7)",
    0x394: "84ee5e219b1e0fa0:504 (sub_1eb7)",
    0x169: "8841e50a96ff1b7a:596 (sub_1de4)",
}
# The procedures that show the window first: the message procedure (a99abe5292620a89:132). The choice's show
# (8841e50a96ff1b7a:434, sub_14dd) comes after its fade out and is CHOICE's own (its doc).
WINDOW_SHOWERS = {0x140: "a99abe5292620a89:132 (sub_083b)"}

# A bust-shot command's commit (sub_2408, 20248512667d12f9:630-684) copies each changed slot's record to the controller
# records, counts them (*1188, :645-657) and marks them pending; the motion manager thread (e8937c67f29cb361:20-81)
# picks a pending record up in its pass and spawns the slot's controller (:59-65), which runs in that same pass: it
# takes its picture (a load when the record names one, else a copy of the shown one), counts itself off (sub_0096,
# 986a81d9438ab4d2:17-19) and yields only until every controller of the batch has taken its picture (sub_00ae, :21-26;
# :66-68 and the same in each kind), then starts the change. So the change starts in the commit's own pass and
# COMMIT_NOW applies its batch at once (rulings W3-R25, W3-R26; the background lines of the reference's re-run auto
# traces: every controller ran in its commit's frame, and its change started there unless a picture load ended a
# controller's turn, which is the load's own latency, taken out of the reference's clock as the load-latency
# adaptation). The controller runs its change in an engine primitive that blocks until the change's time (the path move,
# 986a81d9438ab4d2:107, or the tween, :109; the reference's primitive returns past it by the phase of its start, the
# primitive-overrun adaptation's, ruling W3-R30), then presents the end state (:125) and marks itself done (:14); the
# manager clears the record in its next pass (e8937c67f29cb361:71-77), the first of the next frame, and a commit that
# waits for its records (sub_2408(1) through sub_5af4, 20248512667d12f9:664-670, :1586-1592: a yield loop ended by the
# clear, no click or skip) runs on in that pass: one frame yield after the change's end, after it applies for a change
# without time (COMMIT_NOW's doc; the auto traces' commits with the controllers' primitive overrun taken out: 1 582
# waits, rulings W3-R26, W3-R30).
BUST_COMMIT_TAIL = 1
# The zoom (0x2ca, the controller kind sub_138d, 986a81d9438ab4d2:252-272) blocks in its path primitive until the move
# ends, sets the end scale in one step (:270-271; the lowering's track holds that step a frame after the move's end)
# and returns without a present, so the manager's clear and the waiting script's resume take no frame of their own.
BUST_ZOOM_TAIL = 0

# A sprite command that waits for its change starts its motion record and waits for it with sub_327a(0, slot),
# 76c05c2cc51479f7:788-801, into sub_31d4, :770-776: a yield loop until the motion manager clears the record. A set-up
# (0x300, 0x302 through sub_0114, :73-81) creates the record only for a positive time (none in skip mode or under the
# effect gate, whose duration filter gives it none); a path move of a shown sprite (0x308, sub_1e93, :450) creates it
# through sub_357c (:841-863). The record's thread (the path move, 30f97d339010e6cb:11-21) blocks in the engine's path
# primitive until the change's time, or without time sets the end state and presents (:13-19), and marks itself done;
# the manager clears a done record in its next pass (e8937c67f29cb361:35-51), which runs at the instant the thread
# ended. So for a change with a positive time the runtime's wait is a polled WAIT_FX on the object (the first vblank at
# or after the change's end; with `record` for the path move, which skip mode and the effect gate do not end: there its
# thread's present, one yield, in whose frame the manager clears) and the manager's clear one hand-off yield
# (`SPRITE_WAIT_CLEAR`), gated (in skip mode no record of a set-up, the path move's cleared with its present; the skip
# traces: no wait at the three waiting set-ups, one frame at the 22 waiting path moves). The reference's path primitive
# returns past the first boundary at or after the change's end by the phase of its start (the instruction trace of the
# re-run auto traces, ruling W3-R37): its run past it is the primitive-overrun adaptation's, measured per waiting
# command on its own record. A set-up written with no time keeps its plain WAIT_FX (it has no record); a path move
# written with no time waits on its record as skip mode's does (its WAIT_FX polled with `record`: its thread's present,
# one yield, in whose frame the manager clears; no clear yield): the one traced, (9ccb7abf9a94fa6c, 0x5278), took one
# frame in its auto trace and none in its skip trace, whose host ran that present at the instant of the pass before,
# without a frame (the host-pass tie, testing.md T-TRACE). The removal waits for its record instead (below). The set-ups
# the auto traces time all run a path move (no wipe set-up, b170f900b225f454, waits in them).
SPRITE_WAIT_CLEAR = 1
SPRITE_WAITS = frozenset({0x300, 0x302, 0x308})
SPRITE_MOVE_WAITS = frozenset({0x308})
# The removal (0x306, sub_1a88, 76c05c2cc51479f7:374-393) always creates its fade-out record (sub_374b, :869-871,
# through sub_331e, :805-831) and, with its wait argument set, waits for it whatever its time (:827-828: sub_327a,
# :788-801, and sub_31d4, :770-776, a yield loop until the motion manager clears the record, with no skip or click
# check). The record's thread (7126e674f52615f3:4-36) fades only for a positive time (:12-13), frees the slot's
# animation (sub_03ef, :19) and deletes the sprite and presents (:20-21); the manager clears the record when the thread
# ends. So the waiting removal's wait is the record's (OBJ_REMOVE's `free`, `ir.threads`): its WAIT_FX on the object
# holds hand-off yields until the record has ended, in skip mode too (ruling W3-R36).
REMOVAL = 0x306

# A sprite command's procedure first stops the slot's running motion (ruling W3-R26 E): 0x300 (sub_0a30), 0x301
# (sub_0bf1) and 0x304 (sub_18e2) through sub_06a4 (76c05c2cc51479f7:100), 0x302 (sub_0e04, :206), 0x303
# (sub_12f4, :297), 0x306 (sub_1a88, :380), 0x307 (sub_1bfe, :410), 0x30c (sub_2487: :504, and :516 through sub_37cf)
# and 0x30e (sub_25a6: :534, :580, and :582 through sub_3851) call sub_39d1 (:921-929), which sets the stop flag of
# the slot's motion record when it is active and yields until the record clears (sub_327a, :788-803, through sub_31d4,
# :770-776); 0x308 (sub_1e93: :438, and :450 through sub_357c) and 0x309 (sub_213d: :472, :488) call its sibling
# sub_390d (:900-908), which sets the record's replace flag and waits alike. The record (6888 + slot x 420) holds a
# motion of the motion manager, one kind per record (e8937c67f29cb361:17, :38): a linear move (b9e93622af1582f3), a
# tween (430ea2988a412a3f), a path move (30f97d339010e6cb), a set with its fade (b170f900b225f454), a fade-out removal
# (7126e674f52615f3), a scroll (ef12920fe368d002), a keyframed motion (a77502525a0a6625); the lowered commands start
# them as OBJ_SET's fade (0x300, 0x302 through sub_0114, :73-81), OBJ_TWEEN and OBJ_TRACK (0x308, 0x309: path moves),
# OBJ_REMOVE's fade (0x306, 0x307: the fade-out), OBJ_SCROLL (0x30c) and the looping OBJ_TRACK (0x30e). The manager, in
# its pass after the script's, notifies the running motion's thread (e8937c67f29cb361:42, :47), which ends it, and
# clears the record in its next turn (:51); the script sees the clear one pass of the threads after its stop: one
# hand-off yield (the auto traces' stops of a running motion: 0x306 at (2269f56de7c8d3fc, 0x30764) and 0x308 at
# (2269f26de7c8cee3, 0x2d3a0), one frame each; the background lines of their re-runs show the manager's notify in the
# stop's own pass).
MOTION_STOPS = frozenset({0x300, 0x301, 0x302, 0x303, 0x304, 0x306, 0x307, 0x308, 0x309, 0x30C, 0x30E})
MOTION_STOP_HANDOFF = 1
# A motion the script started in the same pass is still a record the manager has not taken (state 0, its thread not yet
# spawned, e8937c67f29cb361:35-39). A stop flag (sub_39d1) on such a record makes the manager clear it in its next pass
# (:40-51: no thread to notify), the one hand-off yield of a running motion. The replace flag (sub_390d, 0x308 and
# 0x309) does not stop the manager's start: in its next pass it spawns the motion's thread (:36-39), in the pass after
# it notifies it (:45-47; the thread ends the motion and marks it done, 430ea2988a412a3f:10-20), then clears the
# record (:51): three hand-off yields (ruling W3-R27; the instruction trace at (9ccb7abf9a94fa6c, 0x4c48): the
# manager's spawn in the stop's pass, its notifies 15 and 32 ms later, the command's new record 48 ms after the stop).
MOTION_REPLACES = frozenset({0x308, 0x309})
MOTION_REPLACE_NEW_HANDOFF = 3


def motion_stop_new(token: int) -> int:
    """The hand-off yields a command's stop holds when its slot's motion was started in the same step (`stop_new`)."""
    return MOTION_REPLACE_NEW_HANDOFF if token in MOTION_REPLACES else MOTION_STOP_HANDOFF


# The game's animation manager (ruling W3-R34; 1857cf18cb12396b:11-45): a thread that takes one message
# per pass, after its yield; freeing a running animation yields once more for its stepper (sub_01fa calling sub_01ca,
# :72-90). The sprite set-ups (0x300 sub_06a4, 0x302 sub_0e04) free their slot's animation first: sub_2fa8(slot)
# (76c05c2cc51479f7:104, :210; body :714-740) posts one free (sub_2f5c, :708-712), yields once and then while the slot's
# animation runs (sub_2d81, :664-666). The animated sprite then starts its animation (sub_311b, :755-768, after the
# sprite is set, :225-242): it posts the start, switches to the manager and yields until its reply (the manager loads
# the patterns and replies, sub_0af5, 1857cf18cb12396b:258-312). A sprite's removal (0x306, sub_1a88, 76c05c2cc51479f7:
# 374-393) creates a removal record whose thread, after its fade, frees the slot's animation the same way (sub_03ef,
# 7126e674f52615f3:16-21, :90-116) and then deletes the sprite and presents. A full-screen transition, before its
# clear, frees the animation of every sprite slot but those that keep a shown sprite at priority 32 or more
# (sub_5072(-1) through sub_51af, 20248512667d12f9:253, :1369-1399: slots 0 to 31).
SETUP = 0x300
ANIMATED = 0x302
ANIMATION_SETUP_FREE = 1
ANIMATION_START = 1
ANIMATION_REMOVAL_FREE = 1
ANIMATION_SWEEP = 32

# A music stop without wait (0x185, 0x195, 0x19d through sub_0792 calling sub_06b6, 200e6c0b8c2c7e73:
# 131-157) does nothing on a silent channel (:133); on a playing one it starts the fade, spawns a music monitor thread
# (76b520cb7a907882), posts it the channel and the time (:142-144) and yields until the monitor has taken them
# (:146-148; the monitor marks it at 76b520cb7a907882:15 after its receive, in the same pass of the threads): one
# hand-off to the game's own thread (ruling W3-R24: one pass, a vblank only when that pass presents, script.md section
# 5). With wait it waits the fade's time instead (:136, no hand-off); the fixed-fade stops (0x184, 0x194, 0x19c,
# sub_0634, :118-129) hand nothing over.
MUSIC_STOP_HANDOFF = 1

# The movie (0x1bf, sub_19dd, 200e6c0b8c2c7e73:569-613): unless it is skipped (seen while skipping, or
# skip mode with the always-skippable setting, :576-579, which leaves the whole block out), the procedure waits 200 ms
# (:582) before it turns the display off and plays the movie, and 200 ms after it (:606) before it turns the display
# back on: timed waits around the movie (ruling W3-R24's STOP B: the reference's 400 ms more over the traced movie).
MOVIE_LEAD_MS = 200
MOVIE_TAIL_MS = 200

# Mode commands that hand the change to the driver thread (sub_07e6 through *0x1330c, as the window's hide does): 0x120
# (player control, 7984b8d75d0e287d:267-281 sub_0baf) only when the value changes, 0x122 and 0x123
# (7984b8d75d0e287d:292-304 sub_0c81, sub_0cb3) always. Measured on the auto traces: 1 frame at most of them, 2 at some
# (the driver's phase).
MODE_HANDOFF = 1
MODE_HANDOFF_ON_CHANGE = frozenset({0x120})
MODE_HANDOFF_ALWAYS = frozenset({0x122, 0x123})

# The shake controller of 0x230 (scene), 0x232 (window), 0x236 (a bust-shot), 0x238 (a sprite) and its stop
# (0x233, 0x237): game code, the handlers at 84ee5e219b1e0fa0:129, :187, :227, :251 calling sub_0526
# (:97), which fills a controller record (sub_4c82, :1414) that the motion manager steps (e8937c67f29cb361:84-140).
# The waveform is the game's; what the engine does with the offsets it sets (obj_set_offset in source pixels,
# obj_set_fixed_offset before the projection) and its random numbers are analysis note A-9's.
# - Time: ticks of 1000 / 250 = 4 ms of the engine clock; the manager runs every tick due since its last pass
#   (e8937c67f29cb361:27), so a late frame catches up.
# - Arguments: speed 0..256, strength -400..400 (source pixels), damping 0..100 (% per segment), direction 0..4
#   (scene, window) or 0..6 (bust-shot, sprite), count 0..10000 (0: endless), wait.
# - A segment lasts 257 - speed ticks. At each segment's start: no segment left ends the shake; the direction
#   angle becomes (angle + 180 + r - spread) mod 360 with r a random integer in [0, 2 * spread]; the target
#   point is (A * cos, A * sin) of that angle (A the amplitude's integer part, cos and sin in 16.16, the
#   product shifted down 16), or the rest point (0, 0) for the last segment; in depth mode the depth target
#   alternates +A / -A (0 for the last); the amplitude then shrinks to amplitude * (100 - damping) / 100
#   (16.16, truncated) and the shake ends when its integer part reaches 0. Within a segment the offset moves
#   linearly from the previous target to this one, tick by tick: prev + (target - prev) * k / segment (integer).
# - Direction: base angle and random spread per direction (SHAKE_DIRECTIONS); a negative strength negates the
#   base angle and the magnitude is used. Directions 5 and 6 shake in depth (6 also on x and y).
# - Stop (sub_06e6, :121; sub_4e4e, :1445): the offset is scaled by an envelope falling linearly from 256 to 0
#   over settle / 4 ticks (e8937c67f29cb361:94); zero settle ends it at once; the offset returns to 0 at the end.
SHAKE_TICK_MS = 1000 // 250  # e8937c67f29cb361:27
SHAKE_SEGMENT_TICKS = 257  # minus the speed (84ee5e219b1e0fa0:1414 sub_4c82: record +64)
# direction -> (base angle in degrees, random spread in degrees, depth mode, x and y) (84ee5e219b1e0fa0:97 sub_0526)
SHAKE_DIRECTIONS = {
    0: (0, 0, False, True),
    1: (45, 0, False, True),
    2: (90, 0, False, True),
    3: (135, 0, False, True),
    4: (90, 45, False, True),
    5: (0, 0, True, False),
    6: (90, 45, True, True),
}

# What the shake procedure does beyond the waveform (sub_0526, 84ee5e219b1e0fa0:97-119; the wait sub_4bde, :1395-1403):
# a shake with no count and no damping (both not positive) records itself for a later load and returns without
# waiting, whatever its wait argument; any other waits, when asked, until the shake ends, a click or skip, and the
# shake runs on after a click or skip. 0x230 sets up one shake per shown sprite and bust-shot and one on the
# background (the background's carries the wait, :129-154). Strength is checked to -400..400, so the 16.16
# amplitude times 100 of the decay stays inside 32 bits for every value the game uses (at most 300).
SHAKE_NO_WAIT = "endless"  # count <= 0 and damping <= 0: the procedure never waits (:102-115)

# The quake (0x3f0 explicit, 0x3f1 preset; 84ee5e219b1e0fa0:867-900): the count passes the duration filter (skip mode
# and the effect gate give 0, and then nothing happens); else the procedure waits 50 ms (a skippable time wait,
# :871) and calls the engine's quake with (pattern, amplitude, frequency, count, damping, 250 / 4 frames per
# second, the click-to-skip setting) (:872). The presets of 0x3f1 (:893-896): amplitude by strength, frequency,
# count and damping by direction. What the engine does with them is analysis note A-9 section 3.2: the wave's
# peak A = amplitude * 2048 in 1/4096 source pixels, floor(rate / frequency) frames per cycle, a 16 ms step.
QUAKE_WAIT_MS = 50
QUAKE_RATE = 250 // 4  # frames per second handed to the engine (:872)
QUAKE_STEP_MS = 1000 // QUAKE_RATE  # A-9 section 3.2: the engine's step timer
QUAKE_AMPLITUDE_UNIT = 2048  # A-9 section 3.2: A = amplitude * 2048 (units of 1/4096 source pixel)
QUAKE_PRESET_AMPLITUDE = (100, 200, 300, 400)  # by strength 0..3
QUAKE_PRESET_FREQUENCY = (20, 20, 20, 60)  # by direction 0..3
QUAKE_PRESET_COUNT = (12, 12, 12, 28)
QUAKE_PRESET_DAMPING = (30, 30, 30, 12)

# The sway of 0x23c (a sprite) and 0x23d (a bust-shot): game code, the handlers at 84ee5e219b1e0fa0:275, :294
# calling sub_4eeb (:1461), stepped by the motion manager (e8937c67f29cb361:146-178). Amplitude and speed are the
# arguments per ten thousand as 16.16 (muldiv(x, 0x10000, 10000)); the period is 1..3840; from the running
# sway's amplitude and speed (0 when none runs) both move linearly to the new values over max(1, ramp / 4)
# ticks, after which a sway whose period, amplitude or speed is not positive ends. Every 4 ms tick the phase
# advances by the speed, modulo the period << 16 (a restarted sway keeps its phase); once per pass the engine
# object parameter 96 gets (period << 16 | phase >> 16, amplitude); the wave the engine draws from it is A-9's.
# The ramp passes the duration filter (skip mode and the effect gate: 0).
SWAY_TICK_MS = 1000 // 250  # e8937c67f29cb361:27, the same ticks as the shake
SWAY_PER = 10000  # amplitude and speed are per ten thousand: muldiv(x, 0x10000, 10000) (84ee5e219b1e0fa0:285-286)

# A bust-shot's or sprite's picture change at a new placement and a take-off stop the slot's shake and sway when the
# outgoing sprite is deleted (986a81d9438ab4d2:128-136, :331-333: a stop with no settle, then the sway cleared): until
# then they keep driving the sprite they were set up on (the controller holds its handle), the outgoing one.

# Engine priorities, the sort key's priority (analysis note A-13 section 3.1): 16 + a bust-shot's priority
# (986a81d9438ab4d2:92, :119) and 16 + a sprite's priority after its remapping (76c05c2cc51479f7:24-31, :43): below 32
# unchanged, 32..59 to 32 more, 60 and above to 47 more; the particle layer 7 (98c81858e96a6256:104, A-14 section
# 3.1), the rain 16 + its 0x3d8 value (84ee5e219b1e0fa0:858-866).
OBJECT_PRIORITY_BASE = 16
# A full-screen transition frees every object whose priority record is below 32 (bgi.slots.CLEAR_PRIORITY,
# 20248512667d12f9:49-78), i.e. below this engine priority: the bound of COMMIT_FADE/RULE/MOVE's clear_below
# (ruling W3-R20; a sprite's record keeps a command priority below 32 unchanged, 76c05c2cc51479f7:24-31, :72).
CLEAR_BELOW_PRIORITY = OBJECT_PRIORITY_BASE + 32
PARTICLE_PRIORITY = 7


def sprite_priority(p: int) -> int:
    """A sprite command's priority as the engine gets it (76c05c2cc51479f7:24-31, :43)."""
    if p >= 32 * 2 - 4:
        p = 123 - 16 + p - (32 * 2 - 4)
    elif p >= 32:
        p = 80 - 16 + p - 32
    return OBJECT_PRIORITY_BASE + p


# The particle layer (0x3c7 configures, 0x3c0 starts; 84ee5e219b1e0fa0:598-606, :676-690; analysis note A-14 section
# 3.1): the amount 0..21 selects a birth every PARTICLE_BIRTH_MS[amount] ms (98c81858e96a6256:117; 0: no births); the
# speed is checked to 0. The rain (0x3d2..0x3d8, then 0x3d0; :746-866; A-14 section 3.3): the colour ARGB is
# (255 - transparency, r, g, b) (:785), 0x3d4's value sets the view angles (only 0 is lowered: the game's one
# site), 0x3d6 the drops per stage, 0x3d8 the priority; a stage every 1000 / 62 ms.
PARTICLE_BIRTH_MS = (0, 2048, 1024, 768, 512, 384, 256, 192, 128, 96, 64, 48, 32, 24, 16, 12, 8, 6, 4, 3, 2, 1)
# The lights' picture (analysis note A-18 section 3.5; ruling LR-40): every light is a scaled copy of the game's one
# system picture of 45 x 43 pixels with alpha; the system pictures' archive (archives.py SYSTEM_PICTURES) holds exactly
# one of that size, which the lowering names in PARTICLES (`bgi.lower_effects`, a copy holding another number fails).
LIGHT_PICTURE_PX = (45, 43)
RAIN_STAGE_MS = 1000 // 62
# The rain's redraw (RAIN's `redraw`, ruling W3-R40): the game sets no redraw interval for its rain screen; the
# engine's frame driver redraws the rain screens and requests a present whenever its next effect frame is due, every
# 1000 / fps ms, 50 ms by default (OpenBGI's format documentation docs/dev/particle_rain.md, "The frame driver"); on
# its engine clock, not from the rain's start: in the reference player's re-run of the one traced rain every multiple
# of 50 ms of its clock has a presenting pass 0-1 ms after it, 422 of 422 (report 99, item 3).
RAIN_REDRAW_MS = 50

# The level of a bust-shot slot (0x2f8 and every staged change): a transparency, 0 opaque to 256 transparent.
# Each staged change records a target level (20248512667d12f9:1643 sub_5cef): 0x2f8's value for the slot if one
# is set (then cleared), else the slot's level when it shows a picture, else 0. A set-up at a new placement
# creates the new sprite fully transparent and brings it linearly to the target over the duration (at once
# with no duration; 986a81d9438ab4d2:85, :107); the cross-fade, move and picture-change procedure and the zoom bring
# the shown sprite's level linearly from the slot's level to the target (986a81d9438ab4d2:228, :268); the commit
# stores the target as the slot's level (20248512667d12f9:686 sub_26c4, :726 sub_296e, :745 sub_2ac9); a take-off
# clears the slot (:754 sub_2b50), so its next set-up starts from 0.


# The message window's text area, where 0x146 / 0x147 place the cursor (text.md section 3, positioned text):
# game code of each copy (the English release's system programs differ), the window manager's set-up
# (d280d81e18d7f219 sub_0031) and the cursor handler (a99abe5292620a89 sub_1993). Per window style (0 the bottom
# window, 1 the
# full page) the area is (cells across x cell width + 8) by (lines x pitch + 8) source pixels, the pitch being
# the font size plus the window's spacing in per cent (integer division); the cursor goes to the area's origin
# plus (x, y) x (cell width, pitch) for unit 0 and x 1 for unit 1 (pixels), for the horizontal styles (style < 3;
# the census has no vertical text); the handler refuses (and leaves the cursor where it is) x not below the cells
# across (unit 0) or the width less a cell plus 1 (unit 1), y not below the lines or the height less a pitch plus
# 1. The cell width is the message font's size.
# - JP: d280d81e18d7f219:23-33 (bottom: 28 x 34 + 8 by 4 lines; page: 14 lines; font 34,
#   spacing 34), a99abe5292620a89:457-470 (the same constants; cell 34, pitch 34 x 134 / 100).
# - EN: the EN copy's census, d280d81e18d7f219:23-33 (70 x 32 / 2 + 8 by 5 lines; page: 19
#   lines; font 32, spacing 25), a99abe5292620a89:474-486 (cell 32, pitch 32 x 125 / 100).
@dataclass(frozen=True)
class TextArea:
    """A window style's text area in source pixels: its size, a character cell's width (the message font's size)
    and the line pitch."""

    width: int
    height: int
    cell: int
    pitch: int


_JP_PITCH = 34 * (100 + 34) // 100
_EN_PITCH = 32 * (100 + 25) // 100
TEXT_AREAS: dict[str, dict[str, TextArea]] = {
    "jp": {
        "adv": TextArea(28 * 34 + 8, 4 * _JP_PITCH + 8, 34, _JP_PITCH),
        "nvl": TextArea(28 * 34 + 8, 14 * _JP_PITCH + 8, 34, _JP_PITCH),
    },
    "en": {
        "adv": TextArea(70 * 32 // 2 + 8, 5 * _EN_PITCH + 8, 32, _EN_PITCH),
        "nvl": TextArea(70 * 32 // 2 + 8, 19 * _EN_PITCH + 8, 32, _EN_PITCH),
    },
}

# The text-flood (ruling W3-R7, confirmed from the unit's own program): in the unit of file hash
# 9ccb7abf9a94fa6c (FNV-1a 64 of its name) the message at 0x576c is drawn in a loop without a line end: instance k
# (from 0) at font size 42 + k (0x14c argument 2) and at the pixel position (56 - size + rand(800), rand(60))
# (0x147 unit 1) in the bottom window; the loop runs as often as a counter says, which grows by one each time the
# scene's choice loop passes and is set back to 30 when it reaches 31, so at most 30 instances. Census
# decompilation of the JP file: counter +1 and the hold at 30 at source lines 363-365, the flood at 680-702
# (size 42 at 680, the font at 691, the cursor at 696, the message at 697, size + 1 at 700). The EN copy's own
# program (its census decompilation): the same loop with rand(500) for x (source lines 650-660), the hold at 30
# at 353. The lowered IR shows the same: the size variable set to 42 before the loop head and incremented once
# per pass, the counter held at 30 (checked at conversion by `textsrc`). The message's source offset by the copy lowered
# (`bgi.copyset`): the EN copy's, which the Steam mode lowers, is the one message of the EN unit's loop of that shape
# (measured on the lowered EN unit 2026-12-17, ruling LR-336: the counter set to 42 before the loop head, stepped by one
# a pass, the count tested against 0 and decremented; the conversion checks it as the JP one's).
TEXT_FLOOD_FILE = 0x9CCB7ABF9A94FA6C
TEXT_FLOOD_MSG = {"jp": 0x576C, "en": 0x54B4}
TEXT_FLOOD_COUNT = 30
TEXT_FLOOD_SIZE_FIRST = 42
TEXT_FLOOD_SIZE_STEP = 1
TEXT_FLOOD_X = {"jp": (56, 800), "en": (56, 500)}  # x = base - size + rand(range), source pixels
TEXT_FLOOD_Y = 60  # y = rand(60), both copies

# The EN copy's custom characters (ruling W3-R8): the English release writes three double-byte codes CP932 does not
# define, EF40, EF41 and EF43; its engine's glyphs for them sit behind the Steam wrapper, which is not opened. They
# are identified by the aligned JP lines (the alignment's pairs, every EN unit holding one, counted): EF40 (383
# occurrences in 46 units) is nearest a U+2015 horizontal bar of its JP line 367 times (runs of it: the dash); EF41
# (156 in 112 units): every one of those JP lines holds a U+266A eighth note; EF43 (11 in 10 units): every one holds
# a U+2606 white star. Adopted from those counts and listed for the owner's eye at the Stage 3 slice. A CP932
# decoder with replacement turns such a code into U+FFFD followed by its trail byte's character, which is how the
# front end finds them (`textsrc`).
EN_CUSTOM_CHARACTERS = {0xEF40: 0x2015, 0xEF41: 0x266A, 0xEF43: 0x2606}

# The chapter menu of the main unit (judgement 0x169, the game's own selection procedure: 8841e50a96ff1b7a:573; the
# buttons at :724-760, sub_24b8: nine of them, button i enabled by the global flag 230 + i read at :746), returning
# i; a right-click returns -1 (back to the title). The timeline's whole-game replay offers a player exactly these.
CHAPTER_MENU_FLAGS = tuple(range(230, 239))
# The title's extra chapter (ruling LR-210): the JP HD copy's title program shows a third button, after new game and
# load, once global flag 101 is set (01b1723b5f91e89c:105 and :383-393 of the JP copy's census; the EN copy's title has
# no such button) and starts the scenario file whose name hashes to TITLE_EXTRA_FILE (:206-210, the KoHD patch's file);
# the flag is set at two sites (546240da7d683452:2048 and 74cd51365fba9dd2:1706 of the JP copy's decompiled scenarios).
TITLE_EXTRA_FILE = "fd29ee12a979cb69"
TITLE_EXTRA_FLAG = 101
# Its music (ruling LR-52: lowered as the ordinary music ops around MENU, the runtime grows no menu music): when the
# copy holds the file (8841e50a96ff1b7a:643) the procedure starts it on BGM stream 0 at full volume 128 of 128, at once
# (:644-645, bgm_play then bgm_pause(.., 1) as the music command's own start, 200e6c0b8c2c7e73 sub_0245), and once a
# chapter is chosen fades it out over 500 ms (:678-681; the duration through sub_27fd, :791, which the effect gate makes
# 0) with no monitor thread; a quit to the title leaves it to the title (:663, goto L_246d). The file: the FNV-1a 64 of
# its source key (the data rule: no name here).
CHAPTER_MENU_MUSIC = 0x60D1DBE8448FD1A2
CHAPTER_MENU_MUSIC_FADE_MS = 500

# Auto mode's delay per byte (script.md section 6, ADR-0031): the message procedure (a99abe5292620a89:
# 202-209) waits, before an auto advance, (4 - w) * n * 45 / 2 ms for an auto-wait setting w below 5, else
# (55 - w) * n * 36 / 10 / 2 ms, n the byte length of the message as it shows it; the setting is the configuration
# block's (a scene's own setting overrides it), whose first-boot default is the spec's
# `runtime.play.params.auto_wait_default` (170f297059956a15:95). The header's auto table holds these
# per-byte delays, one entry per setting (spec/formats.toml script.header.auto_table_entries).
AUTO_WAIT_SETTINGS = SCRIPT_HEADER_AUTO_TABLE_ENTRIES


def auto_ms_per_byte(w: int) -> Fraction:
    """The auto delay per byte, ms, at auto-wait setting `w` (the procedure's two branches)."""
    assert 0 <= w < AUTO_WAIT_SETTINGS, w
    return Fraction((4 - w) * 45, 2) if w < 5 else Fraction((55 - w) * 36, 20)


def auto_wait_of(ms_per_byte: Fraction) -> int | None:
    """The setting whose delay per byte is `ms_per_byte` (a trace's own), None when no setting gives it."""
    return next((w for w in range(AUTO_WAIT_SETTINGS) if auto_ms_per_byte(w) == ms_per_byte), None)


# The typing speed (ruling W3-R18 (ii)): the text-display procedure (1e8e670b4402f093:9-34, sub_0040,
# called with the speed 0..55 by 0x145, a99abe5292620a89:441-455, by 0x125 through
# b566d4fa0f3a2c1c:701-710, and with the player's setting) builds two tables and hands the message
# typing (`set_rich_params`, :21) the speed's entries: the glyph interval, 30, 15, 10, 5, 0 ms for speeds 0..4 and
# 480 * (50 - j) / 50 ms (integer division) for speed 5 + j, 0 at 55; and the glyph fade-in, 150 ms for every speed
# but 4 and 55 (instant: 0). The player's setting at first boot is the spec's `runtime.play.params.text_speed_default`
# (170f297059956a15:94); a scene
# override from 0x125 (with an auto-wait setting of its own) takes precedence over one from 0x145
# (b566d4fa0f3a2c1c:704-705, a99abe5292620a89:447). The typing primitive reveals glyph i after i x interval steps and
# fades it in over the fade's steps, counting its steps at its polls (analysis note A-15 section 2, ruling W3-R46;
# `ir.textpoll`, `bgi.msgpolls` checks the model against every typing end the auto traces show). The same procedure
# gives the plain text's fade-in (`text_set_fade`, :22-32: 15, 10, 8, 5, 1 steps of 8, 8, 8, 8, 0 ms for speeds 0..4,
# (450 * (50 - j) / 50 + 50) / 12 steps of 12 ms for speed 5 + j, 1 step of 0 ms at 55); the page break's form feed
# (0x141, a99abe5292620a89:373-392, typed through the plain text) holds the script those steps' time, the frame
# boundaries it crosses added to the one frame a page break takes with instant text (measured black-box on the same
# traces: 13 page breaks at speeds 50 and 54).
SPEEDS = 56


def glyph_interval_ms(speed: int) -> int:
    """The glyph interval (ms) of a typing speed 0..55 (1e8e670b4402f093:10-17)."""
    assert 0 <= speed < SPEEDS, speed
    return (30, 15, 10, 5, 0)[speed] if speed < 5 else 480 * (50 - (speed - 5)) // 50 if speed < 55 else 0


def glyph_fade_ms(speed: int) -> int:
    """The glyph fade-in (ms) of a typing speed 0..55 (1e8e670b4402f093:11, :15, :18)."""
    assert 0 <= speed < SPEEDS, speed
    return 0 if speed in (4, SPEEDS - 1) else 150


def page_clear_ms(speed: int) -> int:
    """The page break's form feed (ms) at a typing speed 0..55: the plain text's fade-in steps times their length
    (1e8e670b4402f093:22-32)."""
    assert 0 <= speed < SPEEDS, speed
    if speed < 5:
        return (15, 10, 8, 5, 1)[speed] * (8, 8, 8, 8, 0)[speed]
    return 0 if speed == SPEEDS - 1 else (450 * (50 - (speed - 5)) // 50 + 50) // 12 * 12


def speed_table() -> dict[int, tuple[int, int, int]]:
    """Per typing speed, the glyph interval, the glyph fade-in and the page break's form feed (ms): the script
    header's speed table (spec/formats.toml script.header.speed_table_offset)."""
    return {s: (glyph_interval_ms(s), glyph_fade_ms(s), page_clear_ms(s)) for s in range(SPEEDS)}
