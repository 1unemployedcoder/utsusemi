# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# PSPLink's `ld` in the emulator (main.c; ruling LR-257): an EBOOT that loads program.prx beside it as a link run and
# waits for it to unload itself. The gate builds it and the frame-counter build's smoke runs a link run's end through
# it (engine/tests/psp/perf/smoke.sh). MEMSIZE=1: the program it loads sees the user partition as under PSPLink.
#   make -C engine/tests/psp/linkld OUT=<dir>    <dir>/EBOOT.PBP, <dir>/linkld.map

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
HERE := $(US_ROOT)/engine/tests/psp/linkld

OUT ?= $(US_ROOT)/build/linkld
US_PSP_OUT := $(OUT)
US_PSP_NAME := linkld
US_PSP_SRCS := $(HERE)/main.c
US_PSP_LIBS :=
US_PSP_TITLE := Utsusemi link loader
US_PSP_MEMSIZE := 1

.PHONY: all
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk
