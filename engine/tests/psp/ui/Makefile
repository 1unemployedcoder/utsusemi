# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The ui smoke EBOOT (main.c beside this file, ../fx/model.c): built with tools/psp.mk, the engine's flag set and
# pthread-free link, from the engine modules it runs, and run by ../run.sh in PPSSPPHeadless's software renderer with
# the pack files of the synthetic package beside it (`utsusemi convert --synthetic`, written into PKG, a folder outside
# the repository: synthetic data only, rewritten by every run), whose font and interface text block it reads; its unit
# block and backlog entries are synthetic records it writes itself.
#   make -C engine/tests/psp/ui OUT=<dir>                 <dir>/EBOOT.PBP and the link map <dir>/uismoke.map
#   make -C engine/tests/psp/ui OUT=<dir> PKG=<dir> smoke ... then builds the package, runs it, checks its results

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
# audio (with snd, pack, the loader) for the backlog's voice replay, which ui calls; the smoke starts none of them
MODULES := base mem sys io diag dlg save gpu scene text snd pack loader cache audio ui
TIMEOUT_S ?= 120
HERE := $(US_ROOT)/engine/tests/psp/ui
PKG ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-uismoke-package
# the pack files of every class (formats.toml pack.classes; part 0)
CLASSES := script text font ui bg cg obj fx voice se music movie

OUT ?= $(US_ROOT)/build/uismoke
US_PSP_OUT := $(OUT)
US_PSP_NAME := uismoke
US_PSP_INC := -I$(ENGINE) -I$(HERE)
US_PSP_SRCS := $(HERE)/main.c $(US_ROOT)/engine/tests/psp/fx/model.c \
	$(sort $(foreach m,$(MODULES),$(wildcard $(ENGINE)/$(m)/*.c $(ENGINE)/$(m)/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpsppower -lpsputility -lpspaudio -lpspaudiocodec -lpspsascore
US_PSP_TITLE := Utsusemi ui smoke
US_PSP_MEMSIZE := 2

# every verdict the run must write as pass
EXPECT := init texts choice.first choice.moved choice.scroll choice.fade mode.auto mode.skip backlog.newest backlog.older \
	hidden menu config error cases

.PHONY: all smoke
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk

smoke: $(OUT)/EBOOT.PBP
	uv run --locked --project $(US_ROOT)/converter utsusemi convert --synthetic --out "$(PKG)" > $(OUT)/convert.log 2>&1
	$(US_ROOT)/engine/tests/psp/run.sh $(foreach c,$(CLASSES),--file "$(PKG)/$(c)00.usp") \
		$(OUT)/EBOOT.PBP uismoke $(OUT)/run $(TIMEOUT_S) $(foreach e,$(EXPECT),ui.$(e)=pass) \
		ui.choice.answer=10 ui.config.screen=5
