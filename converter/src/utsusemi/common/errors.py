# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The converter's shared error base (docs/design/style.md P-ERR-1): a module raises its own subclass
with the reason and the location; the command line maps the two kinds it must tell apart onto its exit
codes (docs/design/subsystems/converter.md section 7)."""

from __future__ import annotations


class ConverterError(ValueError):
    """A failure the converter reports with its reason and location (the command exits 1)."""


class MissingInputError(ConverterError):
    """An input the command needs does not exist: a copy's folder, a file, an external tool (exit 3)."""
