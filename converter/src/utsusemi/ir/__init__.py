# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The middle of the converter (docs/design/subsystems/converter.md section 3): the IR and the passes
over it. Engine-neutral: it never imports a front end or the back end (A-DEP-2) and names none of the
original engine's vocabulary (docs/design/style.md section 8); what it knows of the target comes through
`target.TargetFacts`, which the back end implements and the command line passes in. Today: `model` (units
of ops with symbolic operands), `target` (the target's facts the passes ask for) and `curves` (curve
tables as data)."""
