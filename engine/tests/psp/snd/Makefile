# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The snd smoke EBOOT (main.c and mixer.c beside this file): built with tools/psp.mk, the engine's flag set and
# pthread-free link, from the engine modules it runs, and run by ../run.sh in PPSSPPHeadless's software renderer with
# bgm_a.mp3 and params.txt of tools/gen_media.py's folder and the pack files of the synthetic package beside it
# (`utsusemi convert --synthetic`, written into PKG, a folder outside the repository: synthetic data only).
#   make -C engine/tests/psp/snd OUT=<dir>                             <dir>/EBOOT.PBP and the link map
#   make -C engine/tests/psp/snd OUT=<dir> MEDIA=<dir> PKG=<dir> smoke ... then runs it and checks its results

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
MODULES := base mem sys snd io pack loader diag audio
TIMEOUT_S ?= 120
MEDIA ?= $(US_ROOT)/build/check/media
PKG ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-sndsmoke-package
# the pack files of every class (formats.toml pack.classes; part 0)
CLASSES := script text font ui bg cg obj fx voice se music movie
HERE := $(US_ROOT)/engine/tests/psp/snd

OUT ?= $(US_ROOT)/build/sndsmoke
US_PSP_OUT := $(OUT)
US_PSP_NAME := sndsmoke
US_PSP_INC := -I$(ENGINE) -I$(HERE)
US_PSP_SRCS := $(HERE)/main.c $(HERE)/mixer.c $(sort $(foreach m,$(MODULES),$(wildcard $(ENGINE)/$(m)/*.c $(ENGINE)/$(m)/psp/*.c)))
US_PSP_LIBS := -lpspaudio -lpspaudiocodec -lpspsascore -lpsppower
US_PSP_TITLE := Utsusemi snd smoke
US_PSP_MEMSIZE := 2

# every check the run must write as pass
EXPECT := init tone.start tone.mixed_and_played tone.period tone.level tone.end_flag with_mix envelope.read fade.start \
	fade.calls fade.in fade.hold fade.out mp3.media mp3.decode mp3.period mp3.level mp3.reset_same mp3.decoders_same \
	mp3.resume mp3.resume_same mp3.played
AUDIO_EXPECT := boot stream clip replay resume

.PHONY: all smoke
all: $(OUT)/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk

smoke: $(OUT)/EBOOT.PBP
	uv run --locked --project $(US_ROOT)/converter utsusemi convert --synthetic --out "$(PKG)" > $(OUT)/convert.log 2>&1
	$(US_ROOT)/engine/tests/psp/run.sh --file $(MEDIA)/params.txt --file $(MEDIA)/bgm_a.mp3 \
		$(foreach c,$(CLASSES),--file "$(PKG)/$(c)00.usp") \
		$(OUT)/EBOOT.PBP sndsmoke $(OUT)/run $(TIMEOUT_S) $(foreach e,$(EXPECT),snd.$(e)=pass) \
		$(foreach e,$(AUDIO_EXPECT),audio.$(e)=pass)
