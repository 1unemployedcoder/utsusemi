# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The video smoke EBOOT (main.c beside this file): built with tools/psp.mk, the engine's flag set and pthread-free link,
# from the engine modules it runs, and run by ../run.sh in PPSSPPHeadless's software renderer with the pack files of
# its package beside it (package.py: tools/gen_media.py's mov25.pmf with a synthetic track, and the pspautotests
# reference PSMF read from the .tools checkout as a test input; written into PKG, a folder outside the repository).
#   make -C engine/tests/psp/video OUT=<dir>                           <dir>/EBOOT.PBP and the link map <dir>/videosmoke.map
#   make -C engine/tests/psp/video OUT=<dir> MEDIA=<dir> PKG=<dir> smoke ... then builds the package, runs it, checks it

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
MODULES := base mem gen sys io pack loader diag gpu snd audio mpeg video
TIMEOUT_S ?= 300
HERE := $(US_ROOT)/engine/tests/psp/video
MEDIA ?= $(US_ROOT)/build/check/media
PKG ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-videosmoke-package
REFERENCE := $(US_ROOT)/.tools/ppsspp/src/pspautotests/tests/video/mpeg/test.pmf
# the pack files of every class (formats.toml pack.classes; part 0)
CLASSES := script text font ui bg cg obj fx voice se music movie

OUT ?= $(US_ROOT)/build/videosmoke
US_PSP_OUT := $(OUT)
US_PSP_NAME := videosmoke
US_PSP_INC := -I$(ENGINE)
US_PSP_SRCS := $(HERE)/main.c $(sort $(foreach m,$(MODULES),$(wildcard $(ENGINE)/$(m)/*.c $(ENGINE)/$(m)/psp/*.c)))
US_PSP_LIBS := -lpspaudio -lpspaudiocodec -lpspsascore -lpspmpeg -lpspdebug -lpspgu -lpspge -lpspdisplay -lpsppower
US_PSP_TITLE := Utsusemi video smoke
US_PSP_MEMSIZE := 2

# every verdict the run must write as pass
EXPECT := init mov25.played mov25.track mov25.sync mov25.cells reference.played reference.sync skip broken \
	sleep.played sleep.sync sleep.cells

.PHONY: all smoke
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk

smoke: $(OUT)/EBOOT.PBP
	uv run --locked --project $(US_ROOT)/converter python -I -B $(HERE)/package.py "$(MEDIA)" "$(REFERENCE)" "$(PKG)"
	$(US_ROOT)/engine/tests/psp/run.sh $(foreach c,$(CLASSES),--file "$(PKG)/$(c)00.usp") \
		$(OUT)/EBOOT.PBP videosmoke $(OUT)/run $(TIMEOUT_S) $(foreach e,$(EXPECT),video.$(e)=pass)
