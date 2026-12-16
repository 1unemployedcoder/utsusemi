# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The runtime EBOOT (architecture.md section 8): every engine module with app's entry (src/app/psp/app_psp.c) and the
# runtime's module information (src/sys/psp/module_info.c), built with tools/psp.mk's flag set and pthread-free link,
# PARAM.SFO MEMSIZE=1 (system.md section 5). The code image is held to spec/modules.toml meta.code_image_max_bytes
# (INV-MEM-4): the link fails above it. The package's pack files go beside the EBOOT on the card.
#   make -C engine OUT=<dir>      <dir>/EBOOT.PBP and the link map <dir>/utsusemi.map
# The test EBOOT of testing.md T-SMOKE (engine/tests/psp/app/) builds the same sources with its own entry.

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))..)
ENGINE := $(US_ROOT)/engine/src
OUT ?= $(US_ROOT)/build/engine

US_PSP_OUT := $(OUT)
US_PSP_NAME := utsusemi
US_PSP_INC := -I$(ENGINE)
US_PSP_SRCS := $(sort $(wildcard $(ENGINE)/*/*.c $(ENGINE)/*/psp/*.c))
# the firmware libraries of the platform modules (gpu, snd, pad, sys; dlg and sys's utility calls are in psp.mk's own)
US_PSP_LIBS := -lpspdebug -lpspgu -lpspge -lpspdisplay -lpspctrl -lpspaudio -lpspaudiocodec -lpspsascore -lpspmpeg -lpsppower
US_PSP_TITLE := Utsusemi
US_PSP_MEMSIZE := 1
US_PSP_RUNTIME := 1

.PHONY: all image card
all: $(OUT)/EBOOT.PBP image

# The owner's card (PLAN.md Stage 3's slice): the runtime EBOOT and the converted package's pack files into
# <card>/PSP/GAME/utsusemi/, the package beside the EBOOT as the runtime reads it (us_app_paths); with DEBUG=1 the
# frame-counter build (engine/tests/psp/perf: perf.txt and diag.txt beside it at each end of a session or of the
# program, the frame recorder's flash.log; testing.md T-HW-PERF) in its place; the product appends one end line to
# perf.txt (system.md section 6). Nothing on the card is deleted; the package never enters the repository.
#   make -C engine PACKAGE=<converter out> CARD_ROOT=<card>/PSP/GAME [DEBUG=1] card
CARD_ROOT ?=
DEBUG ?=
CARD_EBOOT := $(if $(DEBUG),$(OUT)/perf/EBOOT.PBP,$(OUT)/EBOOT.PBP)
card: $(if $(DEBUG),,$(OUT)/EBOOT.PBP image)
	@[ -n "$(PACKAGE)" ] && [ -f "$(PACKAGE)/script00.usp" ] || { echo "PACKAGE=<the converter's output folder>"; exit 2; }
	@[ -n "$(CARD_ROOT)" ] || { echo "CARD_ROOT=<the card's PSP/GAME>"; exit 2; }
	@case "$(abspath $(CARD_ROOT))/" in "$(US_ROOT)/"*) echo "CARD_ROOT must be the card's PSP/GAME, outside the repository"; exit 2;; esac
	$(if $(DEBUG),$(MAKE) -C $(US_ROOT)/engine/tests/psp/perf OUT=$(OUT)/perf)
	mkdir -p "$(CARD_ROOT)/utsusemi"
	cp "$(CARD_EBOOT)" "$(CARD_ROOT)/utsusemi/EBOOT.PBP"
	cp "$(PACKAGE)"/*.usp "$(CARD_ROOT)/utsusemi/"

include $(US_ROOT)/tools/psp.mk

# INV-MEM-4: the code (the ELF's text) within meta.code_image_max_bytes, read from the generated budget
image: $(OUT)/$(US_PSP_NAME).elf
	@max=$$(sed -n 's/^#define US_BUDGET_CODE_IMAGE_MAX_BYTES \([0-9]*\)u$$/\1/p' $(ENGINE)/gen/us_budget.h); \
	text=$$($(US_PSP_BIN)/psp-size $< | awk 'NR == 2 { print $$1 }'); \
	[ -n "$$max" ] && [ -n "$$text" ] && [ "$$text" -le "$$max" ] || \
		{ echo "$<: code image $$text bytes, at most $$max (INV-MEM-4)"; exit 1; }; \
	echo "$(US_PSP_NAME): code image $$text bytes, at most $$max (INV-MEM-4)"
