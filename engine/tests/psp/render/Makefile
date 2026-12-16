# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The render smoke EBOOT (main.c, cases.c, composite.c, geo.c beside this file, ../fx/model.c): built with tools/psp.mk, the
# engine's flag set and pthread-free link, from the engine modules it runs, and run by ../run.sh in PPSSPPHeadless's
# software renderer with the pack files of the synthetic package beside it (`utsusemi convert --synthetic`, written
# into PKG, a folder outside the repository: synthetic data only, rewritten by every run), then again with its second
# picture set (`--shifted`, into PKG/shifted: the pictures on which PPSSPP measured class G at 3 LSB, ruling LR-70).
#   make -C engine/tests/psp/render OUT=<dir>                 <dir>/EBOOT.PBP and the link map <dir>/rendersmoke.map
#   make -C engine/tests/psp/render OUT=<dir> PKG=<dir> smoke ... then builds both packages, runs it on each, checks
#                                                              the results

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
MODULES := base mem sys io pack loader diag cache gpu vram fx scene text render
TIMEOUT_S ?= 120
HERE := $(US_ROOT)/engine/tests/psp/render
PKG ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-rendersmoke-package
# the pack files of every class (formats.toml pack.classes; part 0)
CLASSES := script text font ui bg cg obj fx voice se music movie

OUT ?= $(US_ROOT)/build/rendersmoke
US_PSP_OUT := $(OUT)
US_PSP_NAME := rendersmoke
US_PSP_INC := -I$(ENGINE) -I$(HERE)
US_PSP_SRCS := $(HERE)/main.c $(HERE)/cases.c $(HERE)/composite.c $(HERE)/geo.c $(US_ROOT)/engine/tests/psp/fx/model.c \
	$(sort $(foreach m,$(MODULES),$(wildcard $(ENGINE)/$(m)/*.c $(ENGINE)/$(m)/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpsppower
US_PSP_TITLE := Utsusemi render smoke
US_PSP_MEMSIZE := 2

# every verdict the run must write as pass
EXPECT := init find scene.place scene.scaled commit.snapshot commit.fade move.slide xfade.g xfade.c xfade.split mask.place mask.moved \
	mask.add composites geo.rotated geo.rotated.cut geo.sway geo.scroll geo.variant geo.warp geo effects.order effects.blur_shift cases

.PHONY: all smoke
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk

smoke: $(OUT)/EBOOT.PBP
	uv run --locked --project $(US_ROOT)/converter utsusemi convert --synthetic --out "$(PKG)" > $(OUT)/convert.log 2>&1
	uv run --locked --project $(US_ROOT)/converter utsusemi convert --synthetic --shifted --out "$(PKG)/shifted" \
		> $(OUT)/convert-shifted.log 2>&1
	$(US_ROOT)/engine/tests/psp/run.sh $(foreach c,$(CLASSES),--file "$(PKG)/$(c)00.usp") \
		$(OUT)/EBOOT.PBP rendersmoke $(OUT)/run $(TIMEOUT_S) $(foreach e,$(EXPECT),render.$(e)=pass)
	$(US_ROOT)/engine/tests/psp/run.sh $(foreach c,$(CLASSES),--file "$(PKG)/shifted/$(c)00.usp") \
		$(OUT)/EBOOT.PBP rendersmoke $(OUT)/run-shifted $(TIMEOUT_S) $(foreach e,$(EXPECT),render.$(e)=pass)
