# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: engine/src/gpu/gpu_port.h (the calls whose bytes grow with their argument), rulings LR-24, LR-54.
"""The display-list bytes of the runtime's GE calls: per gpu port call the bytes it adds at most
(`runtime.gpu.params.port_bytes`, measured on the pinned PSPSDK's libgu: the one source both ports and this package
read), and the three calls whose bytes grow with their argument, as `gpu_port.h` states them: list memory (the jump,
the bytes, the alignment's slack), a batch's vertices (the jump, a whole-pixel sprite each) and a fan (the jump, the
draw, half a sub-pixel sprite a vertex)."""

from __future__ import annotations

from ..gen import params

LIST_START = params.RUNTIME_GPU_PARAMS_PORT_BYTES_LIST_START
FINISH = params.RUNTIME_GPU_PARAMS_PORT_BYTES_FINISH
SET = params.RUNTIME_GPU_PARAMS_PORT_BYTES_SET
SET_SCISSOR = params.RUNTIME_GPU_PARAMS_PORT_BYTES_SET_SCISSOR
TARGET = params.RUNTIME_GPU_PARAMS_PORT_BYTES_TARGET
ALIAS16 = params.RUNTIME_GPU_PARAMS_PORT_BYTES_ALIAS16
SCISSOR = params.RUNTIME_GPU_PARAMS_PORT_BYTES_SCISSOR
CLEAR = params.RUNTIME_GPU_PARAMS_PORT_BYTES_CLEAR
FILL = params.RUNTIME_GPU_PARAMS_PORT_BYTES_FILL
TEX = params.RUNTIME_GPU_PARAMS_PORT_BYTES_TEX
TEX_SYNC = params.RUNTIME_GPU_PARAMS_PORT_BYTES_TEX_SYNC
TEX_FLUSH = params.RUNTIME_GPU_PARAMS_PORT_BYTES_TEX_FLUSH
CLUT = params.RUNTIME_GPU_PARAMS_PORT_BYTES_CLUT
BLEND = params.RUNTIME_GPU_PARAMS_PORT_BYTES_BLEND
LOGIC = params.RUNTIME_GPU_PARAMS_PORT_BYTES_LOGIC
MODULATE = params.RUNTIME_GPU_PARAMS_PORT_BYTES_MODULATE
TEX_ADD = params.RUNTIME_GPU_PARAMS_PORT_BYTES_TEX_ADD
COPY = params.RUNTIME_GPU_PARAMS_PORT_BYTES_COPY
JUMP = params.RUNTIME_GPU_PARAMS_PORT_BYTES_JUMP
DRAW = params.RUNTIME_GPU_PARAMS_PORT_BYTES_DRAW
SPRITE = params.RUNTIME_GPU_PARAMS_PORT_BYTES_SPRITE
SPRITE_FINE = params.RUNTIME_GPU_PARAMS_PORT_BYTES_SPRITE_FINE
LIST = params.RUNTIME_GPU_PARAMS_DISPLAY_LIST_BYTES  # one display list


def list_memory(n: int) -> int:
    """`n` bytes of list memory: the jump over them, the bytes, the 64-byte alignment's slack."""
    return JUMP + n + params.RUNTIME_GPU_PARAMS_PORT_BYTES_LIST_MEMORY_ALIGN


def batch(count: int) -> int:
    """A batch of `count` sprites' whole-pixel vertices: the jump and the vertices."""
    return JUMP + count * SPRITE


def fan(count: int) -> int:
    """A triangle fan of `count` sub-pixel vertices: the jump, the draw and the vertices."""
    return JUMP + DRAW + count * (SPRITE_FINE // 2)
