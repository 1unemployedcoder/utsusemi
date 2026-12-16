<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->
<!-- lint-path: docs/design/fixture.md -->
<!-- lint-what: values written in their units at their precision, structure numbers, list markers -->

# Fixture

The pool block is 64 KiB [s:formats:meta.block=65536]; layers 0, 2–4 (stages 0–4) pass 8 of the frame
draws it: (1) clear, (2) copy. The frame is 480×272 [s:vram:meta.screen[0]=480] [s:vram:meta.screen[1]=272],
W ∈ {3, 5, 7, 9, 15, 37, 75, 193} [s:tests:check3.item1.widths=3|5|7|9|15|37|75|193]; the 99th-percentile error, O(1) allocation,
exit 0/1/2, ≈ 127 000 glyphs [s1:facts.json#en.largest_unit_glyphs=126692], all at 44.1 kHz [s1:jp/inventory/entries.csv#voice.rate.min=44100,#voice.rate.max=44100].
