# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
# Builds one Stage 0 EBOOT variant out of tree with the pspsdk build.mak.
#   make -C bench VARIANT=<v> OUT=<dir>   -> <dir>/EBOOT.PBP, <dir>/PARAM.SFO
#     full   GE/memory/Memory Stick bench            PARAM.SFO MEMSIZE=2 (pspsdk default)
#     mem1   memory-only probe                        MEMSIZE=1
#     audio  sceMp3/sceAudiocodec/SAS bench           MEMSIZE=2
#     vpsmf  video path A: PSMF through sceMpeg       MEMSIZE=2
#     vnal   video path B: raw NAL through mpeg_vsh   MEMSIZE=2
#     sys    save dialog + sleep/resume               MEMSIZE=2
#     check2 owner-proof run: audiocodec concurrency, save (auto + one dialog pair), sleep,
#            video path A                             MEMSIZE=2
# Normally driven by the top-level Makefile.

PSPDEV ?= $(HOME)/pspdev
export PATH := $(PSPDEV)/bin:$(PATH)
PSPSDK := $(PSPDEV)/psp/sdk

# macOS ships GNU make 3.81, whose direct exec of simple recipes ignores an exported
# PATH, so every tool build.mak calls is pinned to an absolute path here.
override CC := $(PSPDEV)/bin/psp-gcc
override CXX := $(PSPDEV)/bin/psp-g++
override AS := $(PSPDEV)/bin/psp-gcc
override LD := $(PSPDEV)/bin/psp-gcc
override AR := $(PSPDEV)/bin/psp-gcc-ar
override RANLIB := $(PSPDEV)/bin/psp-gcc-ranlib
override STRIP := $(PSPDEV)/bin/psp-strip
override MKSFO := $(PSPDEV)/bin/mksfoex
override PACK_PBP := $(PSPDEV)/bin/pack-pbp
override FIXUP := $(PSPDEV)/bin/psp-fixup-imports
override ENC := $(PSPDEV)/bin/PrxEncrypter

VARIANT ?= full
OUT ?= ../build/bench/$(VARIANT)

BENCH_SRCS := main.c runtime.c wdlogic.c ge.c gesuite.c sas.c ms.c b_fetch.c b_alpha.c b_frame.c b_copy.c \
              b_filter.c pixmath.c fmt.c stats.c
AV_SRCS := avmain.c runtime.c wdlogic.c ge.c fmt.c stats.c pixmath.c avmath.c avsys.c media.c mp3dec.c
# psputility, psprtc and libm come from the toolchain specs after libc; listing them here
# too splits their import stubs and psp-fixup-imports refuses ("stubs out of order").
BASE_LIBS := -lpspgu -lpspdmac -lpsppower -lpspaudio -lpspsascore -lpspsystemctrl_user -lpspkubridge
AV_LIBS := -lpspmp3 -lpspaudiocodec $(BASE_LIBS)

ifeq ($(VARIANT),mem1)
# ARK-4 reads MEMSIZE from PARAM.SFO: 1 = maximum extra RAM, 2 = 16 MiB extra.
# `override` keeps build.mak's own EXPAND_MEMORY assignment (default 2) from applying.
override EXPAND_MEMORY := 1
SRCS := $(BENCH_SRCS)
VARIANT_CFLAGS := -DBENCH_MEMONLY=1 -DBENCH_MEMSIZE=1 -DBENCH_NAME='"mem1"' -DBENCH_DIR='"subahibi_mem1"' \
                  -DBENCH_TITLE='"Subahibi Stage 0 memory probe"'
PSP_EBOOT_TITLE := Subahibi Stage 0 Memory (MEMSIZE=1)
LIBS := $(BASE_LIBS)
else ifeq ($(VARIANT),full)
SRCS := $(BENCH_SRCS)
VARIANT_CFLAGS := -DBENCH_MEMSIZE=2
PSP_EBOOT_TITLE := Subahibi Stage 0 Bench
LIBS := $(BASE_LIBS)
else ifeq ($(VARIANT),audio)
SRCS := $(AV_SRCS) audiotest.c codectest.c
VARIANT_CFLAGS := -DBENCH_AUDIO=1 -DBENCH_NAME='"audio"' -DBENCH_DIR='"subahibi_audio"' \
                  -DBENCH_TITLE='"Subahibi Stage 0 audio"'
PSP_EBOOT_TITLE := Subahibi Stage 0 Audio
LIBS := $(AV_LIBS)
else ifeq ($(VARIANT),vpsmf)
SRCS := $(AV_SRCS) videotest.c
VARIANT_CFLAGS := -DBENCH_VIDEO=1 -DBENCH_NAME='"vpsmf"' -DBENCH_DIR='"subahibi_vpsmf"' \
                  -DBENCH_TITLE='"Subahibi Stage 0 video A (PSMF)"'
PSP_EBOOT_TITLE := Subahibi Stage 0 Video A (PSMF)
LIBS := -lpspmpeg $(AV_LIBS)
else ifeq ($(VARIANT),vnal)
SRCS := $(AV_SRCS) videotest.c mpeg_vsh_imports.S
# The raw .nal file (~4 MiB) and the 4 MiB-aligned 2 MiB ddrtop window need a bigger heap.
VARIANT_CFLAGS := -DBENCH_VIDEO=1 -DBENCH_VIDEO_NAL=1 -DBENCH_HEAP_KB=16384 -DBENCH_NAME='"vnal"' \
                  -DBENCH_DIR='"subahibi_vnal"' -DBENCH_TITLE='"Subahibi Stage 0 video B (raw NAL)"'
PSP_EBOOT_TITLE := Subahibi Stage 0 Video B (raw NAL)
LIBS := -lpspmpegbase $(AV_LIBS)
else ifeq ($(VARIANT),sys)
SRCS := $(AV_SRCS) systest.c
VARIANT_CFLAGS := -DBENCH_SYS=1 -DBENCH_NAME='"sys"' -DBENCH_DIR='"subahibi_sys"' \
                  -DBENCH_TITLE='"Subahibi Stage 0 sleep + save"'
PSP_EBOOT_TITLE := Subahibi Stage 0 Sleep + Save
LIBS := $(AV_LIBS)
else ifeq ($(VARIANT),check2)
SRCS := $(AV_SRCS) codectest.c systest.c videotest.c check2.c
VARIANT_CFLAGS := -DBENCH_CHECK2=1 -DBENCH_NAME='"check2"' -DBENCH_DIR='"subahibi_check2"' \
                  -DBENCH_TITLE='"Subahibi Stage 0 Check 2"'
PSP_EBOOT_TITLE := Subahibi Stage 0 Check 2
LIBS := -lpspmpeg $(AV_LIBS)
else
$(error VARIANT must be full, mem1, audio, vpsmf, vnal, sys or check2)
endif

TARGET := $(OUT)/bench
OBJS := $(addprefix $(OUT)/,$(patsubst %.S,%.o,$(SRCS:.c=.o)))
BUILD_PRX := 1
PSP_FW_VERSION := 660
PSP_EBOOT := $(OUT)/EBOOT.PBP
PSP_EBOOT_SFO := $(OUT)/PARAM.SFO
EXTRA_TARGETS := $(PSP_EBOOT)

CFLAGS := -O2 -G0 -std=gnu11 -Wall -Wextra -Werror $(VARIANT_CFLAGS)
LDFLAGS :=

include $(PSPSDK)/lib/build.mak

%.prx: %.elf
	$(PSPDEV)/bin/psp-prxgen $< $@

$(OUT)/%.o: src/%.c src/*.h | $(OUT)
	$(CC) $(CFLAGS) -c -o $@ $<

$(OUT)/%.o: src/%.S | $(OUT)
	$(CC) $(CFLAGS) -c -o $@ $<

$(OUT):
	mkdir -p $@

# The SFO depends on the variant settings only; rebuild it whenever this file changes.
$(PSP_EBOOT_SFO): Makefile | $(OUT)
