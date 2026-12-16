# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The frame-counter build (testing.md T-HW-PERF; PLAN.md Stage 3): the product's engine sources with this folder's
# entry (main.c: the product's run plus an end hook writing perf.txt and diag.txt at each end of a session or of the
# program, and the frame recorder's flash.log with the owner's mark on the pad, and the debug channel of README.md:
# the pad script, the telemetry, the frame dumps; every file in the folder it was started from) in place of
# app/psp/app_psp.c, MEMSIZE=1. The gate builds it and runs its channel in PPSSPPHeadless on a short scenario the
# product plays (`smoke`: package.py's, written into PKG, a folder outside the repository; smoke.sh: ruling LR-142);
# `make -C engine card DEBUG=1` puts it on the owner's card.
#   make -C engine/tests/psp/perf OUT=<dir>                 <dir>/EBOOT.PBP, <dir>/perf.map
#   make -C engine/tests/psp/perf OUT=<dir> PKG=<dir> smoke ... then the channel's run in PPSSPPHeadless, checked, and a
#                                                           link run's end through PSPLink's `ld` in the emulator
#                                                           (engine/tests/psp/linkld: the build's PRX unloads itself)

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../../..)
ENGINE := $(US_ROOT)/engine/src
HERE := $(US_ROOT)/engine/tests/psp/perf

OUT ?= $(US_ROOT)/build/perf
PKG ?= $(patsubst %/,%,$(or $(TMPDIR),/tmp))/utsusemi-perf-package
US_PSP_OUT := $(OUT)
US_PSP_NAME := perf
US_PSP_INC := -I$(ENGINE) -I$(US_ROOT)/engine/tests -I$(US_ROOT)/engine/tests/psp
# linkend.c: the end of a link run, shared with the Check 3 program (engine/tests/psp/linkend.h; ruling LR-257);
# iowatch.c: the watch on main's file and link calls (engine/tests/us_test_iowatch.h; lane PERFIO)
US_PSP_SRCS := $(HERE)/main.c $(HERE)/iowatch.c $(US_ROOT)/engine/tests/psp/linkend.c \
	$(filter-out $(ENGINE)/app/psp/app_psp.c,$(sort $(wildcard $(ENGINE)/*/*.c $(ENGINE)/*/psp/*.c)))
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpspctrl -lpspaudio -lpspaudiocodec -lpspsascore -lpspmpeg -lpsppower
US_PSP_TITLE := Utsusemi (frame counter)
US_PSP_MEMSIZE := 1
US_PSP_RUNTIME := 1
US_PSP_DEBUG := 1
# every firmware file call the build links goes through iowatch.c's wrapper (the C library's among them)
US_PERF_WRAPPED := Open Close Read Write Lseek Remove Mkdir Chdir Getstat Dopen Dread Dclose Devctl
US_PSP_LDEXTRA := $(foreach c,$(US_PERF_WRAPPED),-Wl,--wrap=sceIo$(c))

.PHONY: all smoke
all: $(OUT)/EBOOT.PBP

smoke: $(OUT)/EBOOT.PBP
	$(MAKE) -C $(US_ROOT)/engine/tests/psp/linkld OUT=$(OUT)/linkld
	rm -rf "$(PKG)/perf"
	uv run --locked --project $(US_ROOT)/converter python -I -B $(HERE)/package.py "$(PKG)/perf" > $(OUT)/package.log 2>&1
	$(HERE)/smoke.sh $(OUT)/EBOOT.PBP "$(PKG)/perf" $(OUT)/run 180 $(OUT)/linkld/EBOOT.PBP

include $(US_ROOT)/tools/psp.mk

# The PRX only from an ELF whose every firmware file call (each sceIo stub it links) is one the link wraps: a call left
# unwrapped would escape the watch (iowatch.c; a new one is added to US_PERF_WRAPPED and wrapped there, else the link
# fails on its missing __wrap_).
$(OUT)/$(US_PSP_NAME).prx: $(OUT)/iowatch.ok
$(OUT)/iowatch.ok: $(OUT)/$(US_PSP_NAME).elf $(firstword $(MAKEFILE_LIST))
	@calls="$$($(US_PSP_BIN)/psp-nm $< | sed -n 's/.* T \(sceIo[A-Za-z0-9_]*\)$$/\1/p')"; \
	[ -n "$$calls" ] || { echo "perf: no sceIo stub found in $<"; exit 1; }; \
	missing=""; \
	for c in $$calls; do \
		case " $(addprefix sceIo,$(US_PERF_WRAPPED)) " in *" $$c "*) ;; *) missing="$$missing $$c" ;; esac; \
	done; \
	if [ -n "$$missing" ]; then echo "perf: firmware file calls the link does not wrap (iowatch.c):$$missing"; exit 1; fi; \
	touch $@
