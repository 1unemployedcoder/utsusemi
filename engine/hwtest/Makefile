# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The Check 3 program (README.md beside this file; check3.md, ADR-0036): one EBOOT built with tools/psp.mk, the
# engine's flag set and pthread-free link, from the engine modules it drives. The gate builds it and runs its smoke
# mode (testing.md T-HW-BUILD); the owner runs it on the PSP.
#   make -C engine/hwtest OUT=<dir>                      <dir>/EBOOT.PBP and the link map <dir>/check3.map
#   make -C engine/hwtest OUT=<dir> MEDIA=<dir> stage    ... and the card folder <dir>/card/PSP/GAME/utsusemi_check3
#                                                         (the EBOOT and the synthetic media of tools/gen_media.py);
#                                                         CARD_ROOT=<dir> stages it as <dir>/utsusemi_check3 instead
#                                                         (the top Makefile: build/deploy/PSP/GAME for `make deploy`)
#   make -C engine/hwtest OUT=<dir> MEDIA=<dir> smoke    ... and its PPSSPPHeadless runs: every item it can run on
#                                                         the synthetic package (`utsusemi convert --synthetic` into
#                                                         PKG, outside the repository; its frames file by
#                                                         stage_frames.py --synthetic), item 2 again on its
#                                                         second picture set (`--shifted`, into PKG/shifted), and
#                                                         each seeded verdict path (smoke.sh)
#   make -C engine/hwtest PACKAGE=<converter out> [COST=<cost.json>] CARD_ROOT=<card>/PSP/GAME package
#                                                         the owner's step: the converted package's pack files into
#                                                         <card>/PSP/GAME/utsusemi_check3/package/ and item 3's frames
#                                                         file from COST (default <converter out>/ir/cost.json: pass
#                                                         10's output, `utsusemi lower --traces`) by stage_frames.py,
#                                                         copied onto the card, never into this repository; nothing on
#                                                         the card is deleted

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../..)
ENGINE := $(US_ROOT)/engine/src
HERE := $(US_ROOT)/engine/hwtest
MODULES := base mem gen sys io pad dlg diag gpu vram scene fx snd audio cache loader pack render text mpeg video save
MEDIA ?= $(US_ROOT)/build/check/media
# the synthetic media the items read beside the EBOOT (tools/gen_media.py's folder)
MEDIA_FILES := bgm_a.mp3 bgm_b.mp3 loop.mp3 mp3loop.mp3 mov25.mp3 mov30.mp3 sasloop.vag

OUT ?= $(US_ROOT)/build/check3
US_PSP_OUT := $(OUT)
US_PSP_NAME := check3
US_PSP_INC := -I$(ENGINE) -I$(HERE) -I$(US_ROOT)/engine/tests/psp
# linkend.c: the end of a link run, shared with the frame-counter build (engine/tests/psp/linkend.h; ruling LR-257)
US_PSP_SRCS := $(sort $(wildcard $(HERE)/*.c)) $(US_ROOT)/engine/tests/psp/linkend.c \
	$(sort $(foreach m,$(MODULES),$(wildcard $(ENGINE)/$(m)/*.c $(ENGINE)/$(m)/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpsppower -lpspctrl -lpspaudio -lpspaudiocodec \
	-lpspsascore -lpspmpeg -lpsputility -lpsprtc
US_PSP_TITLE := Utsusemi Check 3
# the engine's own setting (system.md section 5): the measurements run with the RAM the game will have
US_PSP_MEMSIZE := 1

CARD_ROOT ?= $(OUT)/card/PSP/GAME
CARD := $(CARD_ROOT)/utsusemi_check3
# the synthetic package the smoke stages: a folder outside the repository (the converter writes none inside it),
# synthetic data only, rewritten by every run
PKG ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-check3-package
# item 5's smoke package: the video smoke's (our muxer's movie with a synthetic track, the pspautotests reference
# PSMF read from the .tools checkout at test time), likewise outside the repository
MOVIES ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-check3-movies
REFERENCE := $(US_ROOT)/.tools/ppsspp/src/pspautotests/tests/video/mpeg/test.pmf
PY := uv run --locked --project $(US_ROOT)/converter python -I -B

.PHONY: all stage smoke package
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk
# sense.c's tap: every grain snd outputs passes it on its way to the hardware (what the owner hears, measured)
US_PSP_LDFLAGS += -Wl,--wrap=us_snd_out_write
# item3.c's pace of the card in the emulator: io's reads wait a seeded delay while item 3's real frames run
US_PSP_LDFLAGS += -Wl,--wrap=us_io_read

stage: $(OUT)/EBOOT.PBP
	rm -rf $(CARD)
	mkdir -p $(CARD)
	cp $(OUT)/EBOOT.PBP $(CARD)/
	for f in $(MEDIA_FILES); do cp $(MEDIA)/$$f $(CARD)/ || exit 1; done

smoke: stage
	uv run --locked --project $(US_ROOT)/converter utsusemi convert --synthetic --out "$(PKG)" > $(OUT)/convert.log 2>&1
	uv run --locked --project $(US_ROOT)/converter utsusemi convert --synthetic --shifted --out "$(PKG)/shifted" \
		> $(OUT)/convert-shifted.log 2>&1
	mkdir -p $(CARD)/package
	cp "$(PKG)"/*.usp $(CARD)/package/
	$(PY) $(HERE)/stage_frames.py --synthetic $(CARD)/c3frames.txt
	$(PY) $(US_ROOT)/engine/tests/psp/video/package.py "$(MEDIA)" "$(REFERENCE)" "$(MOVIES)" > $(OUT)/movies.log 2>&1
	$(HERE)/smoke.sh $(CARD) $(OUT)/smoke "$(MOVIES)" "$(PKG)/shifted"

package:
	@[ -n "$(PACKAGE)" ] && [ -f "$(PACKAGE)/script00.usp" ] || { echo "PACKAGE=<the converter's output folder>"; exit 2; }
	@case "$(abspath $(CARD_ROOT))/" in "$(US_ROOT)/"*) echo "CARD_ROOT must be the card's PSP/GAME, outside the repository"; exit 2;; esac
	mkdir -p "$(CARD)/package"
	cp "$(PACKAGE)"/*.usp "$(CARD)/package/"
	$(PY) $(HERE)/stage_frames.py "$(or $(COST),$(PACKAGE)/ir/cost.json)" "$(CARD)/c3frames.txt"
