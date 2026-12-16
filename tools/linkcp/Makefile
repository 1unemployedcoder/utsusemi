# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Our copier (main.c; tools/pspkit/linkcp.py): gmake -C tools/linkcp OUT=<dir>
#   -> <dir>/linkcp.prx (what PSPLink's `ld` loads), <dir>/EBOOT.PBP (the gate's PPSSPP smoke) and <dir>/linkcp.map

OUT ?= ../../build/linkcp
US_PSP_OUT := $(OUT)
US_PSP_NAME := linkcp
US_PSP_SRCS := main.c
US_PSP_LIBS :=
US_PSP_TITLE := Utsusemi link copier
US_PSP_MEMSIZE := 2

include ../psp.mk
