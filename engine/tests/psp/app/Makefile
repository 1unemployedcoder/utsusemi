# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The app smoke (testing.md T-SMOKE): the runtime EBOOT in test mode. `all` builds the product EBOOT (engine/Makefile,
# into OUT/runtime) and the test EBOOT: the same engine sources with this folder's entry (main.c) in place of
# app/psp/app_psp.c, ../fx/model.c's CPU model, the runtime's module information, MEMSIZE=1. `smoke` builds the package
# (the converter's utsusemi.cli.appsmoke: the T-HOSTRUN scenarios, a frames unit and a preload unit, synthetic data
# only) into PKG/appsmoke, PKG a folder outside the repository (the gate's is shared with the other smokes), rewritten
# by every run, runs the EBOOT in PPSSPPHeadless through ../run.sh with the trace plan and compares its op trace with
# ir.timeline's (appsmoke --check), then runs it again with the wiring plan (ui, video, fx through the product's
# wiring).
#   make -C engine/tests/psp/app OUT=<dir>                 <dir>/EBOOT.PBP, <dir>/appsmoke.map, <dir>/runtime/EBOOT.PBP
#   make -C engine/tests/psp/app OUT=<dir> PKG=<dir> smoke ... then builds the package, runs it, checks its results

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
HERE := $(US_ROOT)/engine/tests/psp/app
TIMEOUT_S ?= 180
PKG ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-appsmoke-package
# the pack files of every class (formats.toml pack.classes; part 0)
CLASSES := script text font ui bg cg obj fx voice se music movie
PY := uv run --locked --project $(US_ROOT)/converter python -I -B

OUT ?= $(US_ROOT)/build/appsmoke
US_PSP_OUT := $(OUT)
US_PSP_NAME := appsmoke
US_PSP_INC := -I$(ENGINE) -I$(HERE)
US_PSP_SRCS := $(HERE)/main.c $(US_ROOT)/engine/tests/psp/fx/model.c \
	$(filter-out $(ENGINE)/app/psp/app_psp.c,$(sort $(wildcard $(ENGINE)/*/*.c $(ENGINE)/*/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpspctrl -lpspaudio -lpspaudiocodec -lpspsascore -lpspmpeg -lpsppower
US_PSP_TITLE := Utsusemi app smoke
US_PSP_MEMSIZE := 1
US_PSP_RUNTIME := 1

# every verdict the runs must write, and the values they must report: the trace plan's, the wiring plan's
EXPECT := app.plan=pass app.boot=US_OK app.error=US_OK app.sessions=6 app.listed=3 app.frames_compared=pass \
	app.frame.0=pass app.frame.1=pass app.frame.2=pass app.frame.0.ui=1 app.frame.1.ui=1 app.frame.2.ui=1 \
	app.underruns=0 app.nostall=pass app.system_save=US_OK app.rec=pass
EXPECT_WIRE := app.plan=pass app.boot=US_OK app.error=US_OK app.sessions=3 app.underruns=0 wire.choice=pass \
	wire.menu=pass wire.backlog=pass wire.movie=pass wire.lights=pass wire.texts=pass app.rec=pass

.PHONY: all runtime smoke
all: $(OUT)/EBOOT.PBP runtime

include $(US_ROOT)/tools/psp.mk

runtime:
	$(MAKE) -C $(US_ROOT)/engine OUT=$(OUT)/runtime

smoke: $(OUT)/EBOOT.PBP
	rm -rf "$(PKG)/appsmoke"
	$(PY) -m utsusemi.cli.appsmoke "$(PKG)/appsmoke" > $(OUT)/package.log 2>&1
	$(US_ROOT)/engine/tests/psp/run.sh $(foreach c,$(CLASSES),--file "$(PKG)/appsmoke/$(c)00.usp") \
		--file "$(PKG)/appsmoke/plan.txt" $(OUT)/EBOOT.PBP appsmoke $(OUT)/run $(TIMEOUT_S) $(EXPECT)
	$(PY) -m utsusemi.cli.appsmoke --check $(OUT)/run/home/.ppsspp/PSP/GAME/utsusemi_appsmoke/appsmoke.txt \
		"$(PKG)/appsmoke"
	$(US_ROOT)/engine/tests/psp/run.sh $(foreach c,$(CLASSES),--file "$(PKG)/appsmoke/$(c)00.usp") \
		--file "$(PKG)/appsmoke/wire/plan.txt" $(OUT)/EBOOT.PBP appsmoke $(OUT)/runwire $(TIMEOUT_S) $(EXPECT_WIRE)
