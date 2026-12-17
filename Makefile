# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# Subahibi -> PSP-3000: top-level build.
#
#   make                                 build every EBOOT (the bench's and the Check 3 program,
#                                        engine/hwtest) and the synthetic test media; card layout
#                                        (EBOOT + media) in build/deploy/PSP/GAME, utsusemi_check3 included
#   make quick                           the fast checks (tools/check.sh quick): format, static
#                                        checks, lint, specs and codegen diff, generated docs,
#                                        host tests, converter and tool tests; seconds
#   make check                           THE gate (tools/check.sh): everything of `make quick`, then
#                                        the EBOOT builds, the analyze step, the link check, media,
#                                        PPSSPPHeadless smoke runs; non-zero on failure
#                                        (`tools/check.sh [quick] --json` for one JSON document)
#   make deploy [VOLUME=/Volumes/<card>] copy the card folders (the bench's and utsusemi_check3) to the card a PSP in
#                                        USB mode mounts: only files whose SHA-256 differs
#                                        (tools/psp.sh deploy; what the PSP wrote stays)
#   make media                           regenerate build/media (tools/gen_media.py: lame, x264, ffmpeg)
#   make headless                        build PPSSPPHeadless into .tools/ (idempotent)
#   make openbgi                         build the OpenBGI tools into .tools/openbgi (idempotent)
#   make player                          build the reference player (OpenBGI + tools/patches/openbgi:
#                                        window and headless host) into .tools/openbgi-player (idempotent)
#   make data-check GAME_JP=<dir> GAME_EN=<dir> KOHD=<dir> [DATA_OUT=<dir>] [MEASURED=<file>] [ORACLE_FROM=<dir>]
#   make data-check GAME_EN=<dir> [DATA_OUT=<dir>] [INPUTS_ONLY=1]
#                                        the Steam mode (the EN copy alone, ruling LR-336): the copy
#                                        told by its hashes, its inputs, one conversion into
#                                        DATA_OUT/steam (tools/data-check.sh)
#                                        optional, needs the owner's copies (never part of the
#                                        gate): converter inventory + census of each copy into
#                                        DATA_OUT (outside the repo); fails on any undecoded entry,
#                                        a JP command table that is not current / not judged (a
#                                        DATA_OUT without its oracle tables takes them from
#                                        ORACLE_FROM, an earlier DATA_OUT of the same census), or
#                                        game-profile alignment tables that are not current or not
#                                        content-free; generates the budgets
#   make clean

# GNU make 4 or later (ruling LR-79; tools/versions.toml [brew] make): Apple's make 3.81 keeps whole-second mtimes, so a
# source edited within the second of its target's build is not rebuilt. Under 3.x every goal is handed to Homebrew's
# gmake (MAKEFLAGS carries the command line's variables to it); the rest of this file runs on GNU make 4 only.
ifneq ($(filter 3.%,$(MAKE_VERSION)),)
US_GNUMAKE := $(firstword $(shell command -v gmake 2>/dev/null) $(wildcard /opt/homebrew/bin/gmake /usr/local/bin/gmake))
ifeq ($(US_GNUMAKE),)
$(error GNU make $(MAKE_VERSION) keeps whole-second mtimes (ruling LR-79): install GNU make 4 (tools/setup.sh --install) and run gmake)
endif
US_GOALS := $(or $(MAKECMDGOALS),all)
US_REST := $(wordlist 2,$(words $(US_GOALS)),$(US_GOALS))
.PHONY: $(US_GOALS)
$(firstword $(US_GOALS)):
	@$(US_GNUMAKE) --no-print-directory $(MAKECMDGOALS)
ifneq ($(US_REST),)
$(US_REST):
	@:
endif
else

PSPDEV ?= $(HOME)/pspdev
export PSPDEV
export PATH := $(PSPDEV)/bin:$(PATH)

# every Python tool runs on the converter's uv interpreter (the Python of converter/.python-version)
PY := uv run --locked --project converter python -I
BUILD := build
DEPLOY := $(BUILD)/deploy/PSP/GAME
MEDIA := $(BUILD)/media
# bench variant:card folder
EBOOTS := check2:subahibi_check2 full:subahibi_bench mem1:subahibi_mem1 audio:subahibi_audio \
          vpsmf:subahibi_vpsmf vnal:subahibi_vnal sys:subahibi_sys
MEDIA_TOOLS := tools/gen_media.py converter/src/utsusemi/psp/vag.py converter/src/utsusemi/psp/_native.c \
               converter/src/utsusemi/psp/h264.py converter/src/utsusemi/psp/psmf.py converter/src/utsusemi/psp/movie.py \
               converter/src/utsusemi/psp/mp3.py

.PHONY: all eboots media check quick host-tests deploy headless openbgi player data-check clean

all: eboots

media: $(MEDIA)/params.txt

$(MEDIA)/params.txt: $(MEDIA_TOOLS)
	$(PY) tools/gen_media.py $(MEDIA)

eboots: media
	@for e in $(EBOOTS); do \
		v=$${e%%:*}; d=$${e#*:}; \
		$(MAKE) -C bench VARIANT=$$v OUT=$(CURDIR)/$(BUILD)/bench/$$v || exit 1; \
		tools/stage.sh $(BUILD)/bench/$$v/EBOOT.PBP $$d $(MEDIA) $(DEPLOY) || exit 1; \
	done
	$(MAKE) -C engine/hwtest OUT=$(CURDIR)/$(BUILD)/check3 MEDIA=$(CURDIR)/$(MEDIA) CARD_ROOT=$(CURDIR)/$(DEPLOY) stage

host-tests:
	tools/check.sh host-tests

check:
	tools/check.sh

quick:
	tools/check.sh quick

headless:
	tools/build-ppsspp-headless.sh

openbgi:
	tools/build-openbgi.sh

player:
	tools/build-openbgi-player.sh

data-check:
	GAME_JP="$(GAME_JP)" GAME_EN="$(GAME_EN)" KOHD="$(KOHD)" $(if $(DATA_OUT),DATA_OUT="$(DATA_OUT)") \
		$(if $(MEASURED),MEASURED="$(MEASURED)") $(if $(ORACLE_FROM),ORACLE_FROM="$(ORACLE_FROM)") tools/data-check.sh

deploy: eboots
	tools/psp.sh deploy $(if $(VOLUME),--volume "$(VOLUME)")
	sync

clean:
	rm -rf $(BUILD)

endif
