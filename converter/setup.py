# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The C extensions of the converter; everything else is in pyproject.toml."""

import sys

from setuptools import Extension, setup

# style.md X-STD-1; -ffp-contract=off keeps the DCT codec's floating point exact to the bit (A-6 D3.2)
FLAGS = ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wconversion", "-Wsign-conversion", "-Wshadow",
         "-ffp-contract=off"]  # fmt: skip
if sys.platform == "win32":  # MSVC (the Windows build of CI): C11, warnings as errors, no contraction into FMA
    FLAGS = ["/std:c11", "/O2", "/W4", "/WX", "/fp:precise"]

setup(
    ext_modules=[
        # the front end's decoders (only `bgi` knows BGI)
        Extension(
            "utsusemi.bgi._native",
            sources=["src/utsusemi/bgi/_native.c", "src/utsusemi/bgi/_native_dct.c"],
            depends=["src/utsusemi/bgi/_native.h"],
            extra_compile_args=FLAGS,
        ),
        # the back end's VAG ADPCM encoder (`psp.vag`; `psp` never imports `bgi`, A-DEP-2)
        Extension("utsusemi.psp._native", sources=["src/utsusemi/psp/_native.c"], extra_compile_args=FLAGS),
    ]
)
