# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The text smoke EBOOT (main.c beside this file, ../fx/model.c): built with tools/psp.mk, the engine's flag set and
# pthread-free link, from the engine modules it runs, and run by ../run.sh in PPSSPPHeadless's software renderer with
# the pack files of the synthetic package beside it (`utsusemi convert --synthetic`, written into PKG, a folder outside
# the repository: synthetic data only, rewritten by every run).
#   make -C engine/tests/psp/text OUT=<dir>                 <dir>/EBOOT.PBP and the link map <dir>/textsmoke.map
#   make -C engine/tests/psp/text OUT=<dir> PKG=<dir> smoke ... then builds the package, runs it, checks its results

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
MODULES := base mem sys io pack gpu vram scene text
TIMEOUT_S ?= 120
HERE := $(US_ROOT)/engine/tests/psp/text
PKG ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-textsmoke-package
# the pack files of every class (formats.toml pack.classes; part 0)
CLASSES := script text font ui bg cg obj fx voice se music movie

OUT ?= $(US_ROOT)/build/textsmoke
US_PSP_OUT := $(OUT)
US_PSP_NAME := textsmoke
US_PSP_INC := -I$(ENGINE) -I$(HERE)
US_PSP_SRCS := $(HERE)/main.c $(US_ROOT)/engine/tests/psp/fx/model.c \
	$(sort $(foreach m,$(MODULES),$(wildcard $(ENGINE)/$(m)/*.c $(ENGINE)/$(m)/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpsppower
US_PSP_TITLE := Utsusemi text smoke
US_PSP_MEMSIZE := 2

# every verdict the run must write as pass
EXPECT := init font block adv.full adv.typing adv.window nvl.ruby cases

.PHONY: all smoke
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk

smoke: $(OUT)/EBOOT.PBP
	uv run --locked --project $(US_ROOT)/converter utsusemi convert --synthetic --out "$(PKG)" > $(OUT)/convert.log 2>&1
	$(US_ROOT)/engine/tests/psp/run.sh $(foreach c,$(CLASSES),--file "$(PKG)/$(c)00.usp") \
		$(OUT)/EBOOT.PBP textsmoke $(OUT)/run $(TIMEOUT_S) $(foreach e,$(EXPECT),text.$(e)=pass)
