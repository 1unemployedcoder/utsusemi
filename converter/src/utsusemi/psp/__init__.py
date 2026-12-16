# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The PSP back end (docs/design/subsystems/converter.md section 4): the encoders that turn assets into
what the PSP plays. Engine-neutral: it never imports a front end (A-DEP-2) and names none of the
original engine's vocabulary (docs/design/style.md section 8). Today: `vag` (VAG ADPCM; its search in the C
extension `_native`), `h264`
(H.264 access units for the PSP decoder), `psmf` (the PSMF container), `movie` (frames to H.264 in a PSMF),
`resample` and `texture` (picture assets), `derived` (the pixels of converter-made pictures), `atlas` (glyph
atlases), `pcm` (PCM at the package's rate), `mp3` (MP3 streams), `bytecode` (unit blocks), `records` (clips,
movies, tracks, menus), `pack` (the packs), `reread` (the package read back), `manifest` (the build manifest, the
package on disk)."""
