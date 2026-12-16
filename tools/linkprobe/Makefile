# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The link probe (ADR-0089): make -C tools/linkprobe OUT=<dir> [US_PSP_DEFAULT_LIBS=1]
#   -> <dir>/EBOOT.PBP and the link map <dir>/linkprobe.map

OUT ?= ../../build/linkprobe
US_PSP_OUT := $(OUT)
US_PSP_NAME := linkprobe
US_PSP_SRCS := main.c
US_PSP_LIBS :=
US_PSP_TITLE := Utsusemi link probe
US_PSP_MEMSIZE := 2

include ../psp.mk
