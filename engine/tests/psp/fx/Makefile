# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The fx smoke EBOOT (main.c, cases.c, blur.c, particles.c, model.c beside this file): built with tools/psp.mk, the engine's
# flag set and pthread-free link, from the engine modules it runs, and run by ../run.sh in PPSSPPHeadless's
# software renderer.
#   make -C engine/tests/psp/fx OUT=<dir>         <dir>/EBOOT.PBP and the link map <dir>/fxsmoke.map
#   make -C engine/tests/psp/fx OUT=<dir> smoke   ... then runs it and checks its result file

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
MODULES := base mem sys gpu vram gen scene fx
TIMEOUT_S ?= 120
HERE := $(US_ROOT)/engine/tests/psp/fx

OUT ?= $(US_ROOT)/build/fxsmoke
US_PSP_OUT := $(OUT)
US_PSP_NAME := fxsmoke
US_PSP_INC := -I$(ENGINE) -I$(HERE)
US_PSP_SRCS := $(HERE)/main.c $(HERE)/cases.c $(HERE)/moves.c $(HERE)/blur.c $(HERE)/particles.c $(HERE)/model.c \
	$(sort $(foreach m,$(MODULES),$(wildcard $(ENGINE)/$(m)/*.c $(ENGINE)/$(m)/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpsppower
US_PSP_TITLE := Utsusemi fx smoke
US_PSP_MEMSIZE := 2

# every verdict the run must write as pass
EXPECT := fx.init rule.alpha rule.alpha_hard rule.alpha_banded composite.rule composite.rule_banded rule.wipe \
	rule.wipe_banded_seed composite.fade move.slide move.zoom move.zoom_four move.zoom_one move.mosaic_start move.mosaic_early move.mosaic_mid move.mosaic_late \
	filter.blend filter.blend_full filter.add filter.negative_full filter.xor_colour filter.negative_banded \
	filter.luma_white filter.luma_grey filter.luma_red filter.negative_in_place magnify.full magnify.level \
	hard_light.full hard_light.level blur.w3 blur.w3.box blur.w5 blur.w5.box blur.w7 blur.w7.box blur.w9 \
	blur.w9.edge blur.w9.gradient blur.w31 blur.w31.edge blur.w31.gradient blur.w75 blur.w75.edge \
	blur.w75.gradient blur.w193 blur.w193.edge blur.w193.gradient blur.w5.up blur.w15.down blur.w75.down particles.init particles.lights_glow \
	particles.lights_a18 particles.lights_level particles.rain particles.timings

.PHONY: all smoke
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk

smoke: $(OUT)/EBOOT.PBP
	$(US_ROOT)/engine/tests/psp/run.sh $(OUT)/EBOOT.PBP fxsmoke $(OUT)/run $(TIMEOUT_S) \
		$(foreach e,$(EXPECT),$(if $(filter fx.%,$(e)),$(e),fx.$(e))=pass)
