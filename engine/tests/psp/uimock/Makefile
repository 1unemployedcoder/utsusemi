# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The interface mock-ups' EBOOT (main.c and uiscreen.c beside this file; ui.md section 2): built with tools/psp.mk, the
# engine's flag set and pthread-free link, from the engine modules it runs (the gate builds it: tools/check.sh
# ENGINE_BUILDS). The mock-up driver (tools/uimock.py) runs it in PPSSPPHeadless's software renderer beside a package
# and uimock.bin, both outside the repository (the owner's data never enters it).
#   make -C engine/tests/psp/uimock OUT=<dir>             <dir>/EBOOT.PBP and the link map <dir>/uimock.map

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
MODULES := base mem sys io diag dlg save gpu scene text snd pack loader cache audio ui
HERE := $(US_ROOT)/engine/tests/psp/uimock

OUT ?= $(US_ROOT)/build/uimock
US_PSP_OUT := $(OUT)
US_PSP_NAME := uimock
US_PSP_INC := -I$(ENGINE) -I$(HERE)
US_PSP_SRCS := $(HERE)/main.c $(HERE)/uiscreen.c $(sort $(foreach m,$(MODULES),$(wildcard $(ENGINE)/$(m)/*.c $(ENGINE)/$(m)/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpsppower -lpsputility -lpspaudio -lpspaudiocodec -lpspsascore
US_PSP_TITLE := Utsusemi ui mock-ups
US_PSP_MEMSIZE := 2

.PHONY: all
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk
