# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The BGI front end (docs/design/subsystems/converter.md section 2): the only part of the converter
that knows the original engine - its archives, layers, pictures, sounds, BF_Movie, movies and scenario
files, the Stage 1 analysis tools the oracles use (census, traces, evidence, the command table), the
EN/JP alignment and the game profile (`profile`, `profiles/<game>/`).

Game data is read from the owner's copies outside the repository; nothing derived from it is written
inside the repository except the content-free profile tables (`profile.write`)."""
