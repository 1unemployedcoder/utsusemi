# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The slice's test EBOOT (testing.md T-SMOKE and T-PIX on the converter's real package): the same engine sources with
# this folder's entry (main.c: the slice driver, engine/tests/us_test_slice.h) in place of app/psp/app_psp.c, the
# runtime's module information, MEMSIZE=1. The gate builds it; tools/slice.py stages it beside the package in
# PPSSPPHeadless's emulated Memory Stick (outside the gate: the package is the owner's data).
#   make -C engine/tests/psp/slice OUT=<dir>                <dir>/EBOOT.PBP, <dir>/slice.map

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
HERE := $(US_ROOT)/engine/tests/psp/slice

OUT ?= $(US_ROOT)/build/slice
US_PSP_OUT := $(OUT)
US_PSP_NAME := slice
US_PSP_INC := -I$(ENGINE) -I$(US_ROOT)/engine/tests
US_PSP_SRCS := $(HERE)/main.c \
	$(filter-out $(ENGINE)/app/psp/app_psp.c,$(sort $(wildcard $(ENGINE)/*/*.c $(ENGINE)/*/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpspctrl -lpspaudio -lpspaudiocodec -lpspsascore -lpspmpeg -lpsppower
US_PSP_TITLE := Utsusemi slice
US_PSP_MEMSIZE := 1
US_PSP_RUNTIME := 1

.PHONY: all
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk
