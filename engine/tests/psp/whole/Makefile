# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The whole game's test EBOOT (tools/wholegame.py `ppsspp`): the same engine sources with this folder's entry (main.c:
# the slice's driver, engine/tests/us_test_slice.h) in place of app/psp/app_psp.c, the runtime's module information,
# MEMSIZE=1, and the firmware's display-list calls routed to ge_off.c by the link (the GE is given a session's lists
# only within its plan's windows before the dumps, a GE pass's; none in a plain run). The gate
# builds it and runs it in PPSSPPHeadless on a synthetic session against the host run and in a GE pass (`smoke`:
# tools/wholegame.py smoke, its package and run folder in PKG, a folder outside the repository); tools/wholegame.py
# ppsspp and gepass stage it beside the owner's package outside the gate.
#   make -C engine/tests/psp/whole OUT=<dir>                <dir>/EBOOT.PBP, <dir>/whole.map
#   make -C engine/tests/psp/whole OUT=<dir> PKG=<dir> smoke ... then the synthetic session in PPSSPPHeadless, checked

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
HERE := $(US_ROOT)/engine/tests/psp/whole

OUT ?= $(US_ROOT)/build/whole
PKG ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-whole-package
US_PSP_OUT := $(OUT)
US_PSP_NAME := whole
US_PSP_INC := -I$(ENGINE) -I$(US_ROOT)/engine/tests
US_PSP_SRCS := $(HERE)/main.c $(HERE)/ge_off.c \
	$(filter-out $(ENGINE)/app/psp/app_psp.c,$(sort $(wildcard $(ENGINE)/*/*.c $(ENGINE)/*/psp/*.c)))
GE_OFF_WRAP := -Wl,--wrap=sceGeListEnQueue,--wrap=sceGeListEnQueueHead,--wrap=sceGeListUpdateStallAddr \
	-Wl,--wrap=sceGeListSync,--wrap=sceGeDrawSync
US_PSP_LIBS := $(GE_OFF_WRAP) -lpspdebug -lpspgu -lpspge -lpspdisplay -lpspctrl -lpspaudio -lpspaudiocodec \
	-lpspsascore -lpspmpeg -lpsppower
US_PSP_TITLE := Utsusemi whole game
US_PSP_MEMSIZE := 1
US_PSP_RUNTIME := 1

.PHONY: all smoke
all: $(OUT)/EBOOT.PBP

smoke: $(OUT)/EBOOT.PBP
	rm -rf "$(PKG)/whole"
	uv run --locked --project $(US_ROOT)/converter python -I -B $(US_ROOT)/tools/wholegame.py smoke --out "$(PKG)/whole" \
		--eboot $(OUT)/EBOOT.PBP --json

include $(US_ROOT)/tools/psp.mk
