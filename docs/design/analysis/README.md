<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Analysis notes (clean-room boundary)

This folder is the only place in the repository where a GPL source (OpenBGI, PPSSPP) may be
named by file and line (style rule L-CR-5). It exists for the clean-room process of L-CR-1:
someone reads the GPL code for **behaviour**, writes a fact note here in their own words
(formulas, tables, numbers, traced evidence), the note is reviewed, and implementers then work
from the note and the design — never from the source. Implementer-facing documents
(`docs/design/subsystems/`, module READMEs, code) cite notes by number (A-n), not the sources.

Each note, once written, has: the question; the evidence (trace lines by site key, measured
values, the reference player's observable output); the fact in our words; who read the source
and who implemented from the note (never the same agent session).

## Written notes

| Note | Question | Used by | Read |
|---|---|---|---|
| [A-1](A-1.md) | perspective depth z → scale in both branches (16.16, d = 640), the position projection and pixel snap, the depth range the game uses, depth in motion | `ir.scale`, render.md §2, §10, R-5 | notes session N, 2026-11-30 |
| [A-2](A-2.md) | the bust-shot cross-fade: which commands mix, the mixed area (the union of both pictures at their origins), the per-pixel rule, the ratio over time, distance to a premultiplied lerp | render.md §9, `ir.xfade`, ADR-0030, Check 3 item 2 | notes session N, 2026-11-30 |
| [A-3](A-3.md) | the horizontal blur of `0x340`: the box operator and its arithmetic, edges, the fade as a tween of the half-width | render.md §7, ADR-0013, `ir.prerender` | notes session N, 2026-11-30 |
| [A-4](A-4.md) | the diffusion of `0x351`: the random vector map, the level and the morph between maps, the displacement, bilinear sampling, edges | `ir.prerender`, render.md §8.1, ADR-0013 | notes session N, 2026-11-30 |
| [A-5](A-5.md) | sprite masks: a full-screen gray picture in screen coordinates, the alpha rule, the reference's 24-bit case, moving masked sprites | `ir.masks`, render.md §5 | notes session N, 2026-11-30 |
| [A-6](A-6.md) | CompressedBG v2 and the streamed BF_Movie: format, code trees and their tie rule, the IDCT arithmetic and sample rule, colour, alpha forms, malformed input, GARbro's usable and unusable parts | `bgi._native` (R-1), T-DECODE-ID | notes session N, 2026-11-30 |
| [A-7](A-7.md) | the PSMF header and its program stream: every header field, pack groups, the AU table, PES forms, timestamps, padding, the SCR schedules, what the readers check | `psp.psmf` (R-17), Check 3 item 5 | notes session N, 2026-11-30 |
| [A-8](A-8.md) | curve shapes 0 … 15: which commands carry them, the used indices, one family of shapes for every kind, the time base, the reciprocal domain of layer scales, the quantised pipeline | ADR-0019, render.md §2, R-29 | notes session N, 2026-11-30 |
| [A-9](A-9.md) | shake, quake and sway: what the engine does with the values the game passes (units, the per-tick arithmetic, the random generator and its seed, how each ends, skip and the effect gate) | `SHAKE`, `SHAKE_STOP`, `QUAKE`, `SWAY` (ADR-0079, ruling W3-R11), `bgi.lower_effects` | notes session N2, 2026-11-30 |
| [A-10](A-10.md) | the background layer geometry of `0x248` (pan) and `0x24c` (zoom): placement, centre, scale, the darkening | `XFORM`, `TINT` (ADR-0078), `bgi.lower_effects`, `bgi.motion` | notes session N2, 2026-11-30 |
| [A-11](A-11.md) | the keyframed motion behind `0x30e`: the keyframe array, the spline per segment, looping, the end | `OBJ_TRACK` (ADR-0019), `[asset.track]`, `bgi.paths` | notes session N2, 2026-11-30 |
| [A-12](A-12.md) | the animated sprite behind `0x302`: no engine primitive (the game's own animation thread swaps the bitmap) | nothing to implement (ruling W3-R6); the record of why | notes session N2, 2026-11-30 |
| [A-13](A-13.md) | object parameter 0x8100, the draw order of objects with equal sort keys, the sprite draw modes (hard light) | `blend.hard_light`, the engine-priority sort keys (`bgi.lower_emit`), render.md §2 | notes session N2, 2026-11-30 |
| [A-14](A-14.md) | particles and rain: what the commands hand the engine, spawning, motion, drawing, seeding, the removal at a full-screen transition | `PARTICLES`, `PARTICLES_OFF`, `RAIN` (ADR-0065), `bgi.lower_effects` | notes session N2, 2026-11-30 |
| [A-15](A-15.md) | the reference's typing primitive: glyph timing at a speed (the poll model, ruby readings), the voiced auto advance (three polls under the presents rule, the cursor), the pass cadence | `ir.timeline`, script.md §6, T-TRACE (W3-R46) | clean-room reader, wave-3 acceptance, 2026-12-02 |
| [A-16](A-16.md) | the reference's present requests: which engine-side changes ask for a present, per effect (tweens and paths at their values' resolutions, the first and end steps, the managers' ticks, particles, rain, the quake's hold), runs A and B measured | `ir.presents`, `ir.threads`, script.md §5, T-TRACE (W3-R49) | clean-room reader, wave-3 acceptance, 2026-12-02 |
| [A-17](A-17.md) | colour filters, the rule ramp, the moving transitions: the filter kinds' per-pixel arithmetic and where they apply, how a filter's strength moves, the rule (mask) transition's ramp and softness, the moving transitions of `0x284` | fx passes 1, 3, 6, 7 (render.md §3.3), `FILTER`, `BG_RULE`, `COMMIT_RULE`, `COMMIT_MOVE` (ruling LR-15) | clean-room reader, brief 207, 2026-12-04 |
| [A-18](A-18.md) | the reference player's particle and rain frame statistics at the four sites: births, lights alive frame by frame, lifetimes and exits, the level over a light's life, the share drawn and their sizes, the rain's stages and streaks, agreement with A-14, what a player sees and what is noise | `ir.cost` (the lights drawn), the particle and rain runtime (ADR-0065), render.md §8 | clean-room reader, brief 234, 2026-12-04 |
| [A-19](A-19.md) | the bust-shot composition mid-change at T-PIX's seven object-mid sites: what the original draws between a change's start and end, the controller path operands A-2 and A-8 leave out, when a change starts, staging against a running change, the depth-0 two-picture draw, frame-by-frame numbers, where our model and our frames differ | `play` (the set-up fade with a tween), render.md §9 (class X), T-PIX | clean-room reader, brief 341, 2026-12-06 |
