# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""What the Steam mode (the EN Steam copy alone, `utsusemi.bgi.copyset.Mode.STEAM`; ruling LR-336) needs to know of
the EN copy beyond what its own files say: identifiers and our words only (profile.md section 1).

The movies: the EN copy holds its five movies in five archives, four of the names the JP copy's movie archives have; its
script names the fifth movie by the JP copy's archive (dd4759f889eee827), which in the EN copy holds pictures, while the
movie lies in another archive (f179cdef997019f5) no load of the copy names. Measured 2026-12-17 on the owner's copies
(their inventories): the movie of that archive plays 256.056 s against the JP movie's 256.152 s, the other four pairs
differ by 0.07 s at most, and no other movie archive is unnamed. The EN engine was not run on that site (no reference
trace of the EN copy): the port plays the movie the JP copy plays there, from the EN copy's archive that holds it."""

# a movie operand's archive -> the archive that holds the movie, each as its name's FNV-1a 64 (ruling LR-77)
MOVIE_ALIASES = {"dd4759f889eee827": "f179cdef997019f5"}

# The voices of the EN copy its own files cannot give (Steam mode: no other copy holds them), by the FNV-1a 64 of their
# source keys: one voice whose Ogg stream fails its page CRC (measured 2026-12-17: the EN inventory's one failure; the
# Stage 1 inventory found the same, PLAN.md). Its line is shown without its voice (the lowering emits no VOICE_PLAY).
BROKEN_VOICES = frozenset({"0972a7d02b5aea3e"})

# The skip mode's pacing of waiting messages (`plan.build`'s skip_frames_per_page): no reference trace of the EN copy
# exists, so the Steam mode takes the JP reference's (its 28 skip traces: 9 269 messages over 16 125 frames, most
# waiting messages one frame apart; `bgi.tracecheck.skip_pacing`, measured 2026-12-17). Both builds run one engine
# family (the dispatch tables name the same 276 commands; census of each copy).
SKIP_FRAMES_PER_PAGE = 1
