# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The gpu smoke EBOOT (main.c beside this file): built with tools/psp.mk, the engine's flag set and pthread-free
# link, from the engine modules it runs, and run by ../run.sh in PPSSPPHeadless's software renderer.
#   make -C engine/tests/psp/gpu OUT=<dir>         <dir>/EBOOT.PBP and the link map <dir>/gpusmoke.map
#   make -C engine/tests/psp/gpu OUT=<dir> smoke   ... then runs it and checks its result file

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
MODULES := base mem sys gpu vram
TIMEOUT_S ?= 60

OUT ?= $(US_ROOT)/build/gpusmoke
US_PSP_OUT := $(OUT)
US_PSP_NAME := gpusmoke
US_PSP_INC := -I$(ENGINE)
US_PSP_SRCS := $(abspath main.c) $(sort $(foreach m,$(MODULES),$(wildcard $(ENGINE)/$(m)/*.c $(ENGINE)/$(m)/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpsppower
US_PSP_TITLE := Utsusemi gpu smoke
US_PSP_MEMSIZE := 2

.PHONY: all smoke
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk

smoke: $(OUT)/EBOOT.PBP
	$(US_ROOT)/engine/tests/psp/run.sh $(OUT)/EBOOT.PBP gpusmoke $(OUT)/run $(TIMEOUT_S) \
		gpu.init=pass gpu.fence=pass gpu.vblanks=pass gpu.display=pass gpu.swap=pass gpu.pattern=pass \
		gpu.debug_text.display=pass gpu.debug_text=pass gpu.t4.replace=pass gpu.t4.blend=pass gpu.batch=pass \
		gpu.facts=pass
