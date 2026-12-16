# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The engine's PSP build recipe (docs/design/style.md section 3; ADR-0089): the full flag set and
# a link that names its libraries itself. psp-gcc's default library spec adds -lpthreadglue
# -lpthread (pthread-embedded, LGPL-2.1), and libcglue's __libcglue_init calls
# __libpthreadglue_init, whose weak default in libcglue calls pthread_init. This recipe links with
# -nodefaultlibs and the same list minus the two pthread libraries, plus nopthread.c, whose strong
# no-op __libpthreadglue_init keeps libcglue's weak one, and with it pthread, out of the link.
# `tools/lint.py link --map <map>` fails on any member of libpthread.a or libpthreadglue.a.
#
# Set before including:
#   US_PSP_OUT      output directory (absolute or relative to the including Makefile)
#   US_PSP_NAME     base name of the ELF, PRX and map
#   US_PSP_SRCS     C sources
#   US_PSP_INC      include flags of the sources, e.g. -I$(US_ROOT)/engine/src (optional)
#   US_PSP_LIBS     firmware stub libraries the program uses, e.g. -lpspdisplay -lpspge
#   US_PSP_TITLE    PARAM.SFO title
#   US_PSP_MEMSIZE  PARAM.SFO MEMSIZE: 1 = maximum extra RAM (ARK-4), 2 = the pspsdk default
#   US_PSP_RUNTIME  1 for the runtime's EBOOTs (engine/Makefile, engine/tests/psp/app/): they link the runtime's
#                   module information, engine/src/sys/psp/module_info.c, and their PRX is made only from an ELF
#                   whose image leaves the planned cache pool (below); every other EBOOT names its own module
#                   information and the file is dropped from its sources
#   US_PSP_DEBUG    1: the objects carry debug lines (-g, which changes no code), so psp-addr2line maps an address of
#                   the ELF to its file and line (the frame-counter build: tools/psp.sh exception) (optional)
#   US_PSP_LDEXTRA  further link flags (optional; the frame-counter build's `-Wl,--wrap=` of each firmware file call,
#                   engine/tests/psp/perf/iowatch.c)
# Produces $(US_PSP_OUT)/EBOOT.PBP and the link map $(US_PSP_OUT)/$(US_PSP_NAME).map.
# US_PSP_DEFAULT_LIBS=1 links with psp-gcc's default library spec instead: only the seeded
# violation of `lint.py link` (tools/lint_fixtures/C-THR-4) builds that way.

PSPDEV ?= $(HOME)/pspdev
US_PSPSDK := $(PSPDEV)/psp/sdk
US_PSP_BIN := $(PSPDEV)/bin
US_PSP_MK_DIR := $(dir $(lastword $(MAKEFILE_LIST)))
include $(US_PSP_MK_DIR)flags.mk

# newlib, libcglue and the firmware stubs of psp-gcc's *lib spec, without -lpthreadglue -lpthread,
# and libgcc on both sides as the driver's own sequence places it
US_PSP_SYSLIBS := -lgcc -lm -Wl,--start-group -lcglue -lc -Wl,--end-group -lpsputility -lpsprtc \
	-lpspnet_inet -lpspnet_resolver -lpspsdk -lpspmodinfo -lpspuser -lgcc
US_PSP_LDFLAGS := -L$(US_PSPSDK)/lib -specs=$(US_PSPSDK)/lib/prxspecs -Wl,-q,-T$(US_PSPSDK)/lib/linkfile.prx \
	-Wl,-zmax-page-size=128

ifneq ($(US_PSP_RUNTIME),1)
US_PSP_SRCS := $(filter-out %/engine/src/sys/psp/module_info.c,$(US_PSP_SRCS))
endif
US_PSP_OBJS := $(addprefix $(US_PSP_OUT)/,$(notdir $(US_PSP_SRCS:.c=.o)))
ifeq ($(US_PSP_DEFAULT_LIBS),1)
US_PSP_LINK := $(US_PSP_OBJS) $(US_PSPSDK)/lib/prxexports.o $(US_PSP_LIBS)
else
US_PSP_OBJS += $(US_PSP_OUT)/nopthread.o
US_PSP_LINK := -nodefaultlibs $(US_PSP_OBJS) $(US_PSPSDK)/lib/prxexports.o $(US_PSP_LIBS) $(US_PSP_SYSLIBS)
endif

$(US_PSP_OUT)/EBOOT.PBP: $(US_PSP_OUT)/$(US_PSP_NAME).prx $(US_PSP_OUT)/PARAM.SFO
	$(US_PSP_BIN)/pack-pbp $@ $(US_PSP_OUT)/PARAM.SFO NULL NULL NULL NULL NULL $< NULL

$(US_PSP_OUT)/$(US_PSP_NAME).prx: $(US_PSP_OUT)/$(US_PSP_NAME).elf
	$(US_PSP_BIN)/psp-prxgen $< $@

$(US_PSP_OUT)/$(US_PSP_NAME).elf: $(US_PSP_OBJS)
	$(US_PSP_BIN)/psp-gcc $(US_PSP_LDFLAGS) $(US_PSP_LDEXTRA) -Wl,-Map,$(US_PSP_OUT)/$(US_PSP_NAME).map $(US_PSP_LINK) -o $@
	$(US_PSP_BIN)/psp-fixup-imports $@

$(US_PSP_OUT)/PARAM.SFO: $(firstword $(MAKEFILE_LIST)) | $(US_PSP_OUT)
	$(US_PSP_BIN)/mksfoex -d MEMSIZE=$(US_PSP_MEMSIZE) '$(US_PSP_TITLE)' $@

# one rule per source, by its path (two sources may not share a file name); each object also depends on the headers its
# source included at its last compile (-MMD -MP writes <object>.d beside it, read below), so a header edited alone
# rebuilds every object that includes it
define US_PSP_COMPILE
$(US_PSP_OUT)/$(notdir $(1:.c=.o)): $(1) $(MAKEFILE_LIST) | $(US_PSP_OUT)
	$(US_PSP_BIN)/psp-gcc $(US_PSP_CFLAGS) $(if $(filter 1,$(US_PSP_DEBUG)),-g) -MMD -MP $(US_PSP_INC) -c -o $$@ $$<
endef
$(foreach s,$(US_PSP_SRCS) $(US_PSP_MK_DIR)nopthread.c,$(eval $(call US_PSP_COMPILE,$(s))))
-include $(US_PSP_OBJS:.o=.d)

$(US_PSP_OUT):
	mkdir -p $@

ifeq ($(US_PSP_RUNTIME),1)
# INV-MEM-4, ruling LR-301: the boot takes the planned cache pool (gen/us_budget.h US_BUDGET_POOL_BLOCKS, the converter's)
# from the largest block left, so a runtime EBOOT's image must leave it: by the budget's figures, the application RAM
# less the libc heap, main's stack, the arenas before the pool and this ELF's text, data and bss, in blocks of formats
# meta.block, at least the planned pool. The PRX only from such an ELF.
US_PSP_GEN := $(abspath $(US_PSP_MK_DIR)../engine/src/gen)
$(US_PSP_OUT)/$(US_PSP_NAME).prx: $(US_PSP_OUT)/pool.ok
$(US_PSP_OUT)/pool.ok: $(US_PSP_OUT)/$(US_PSP_NAME).elf $(US_PSP_GEN)/us_budget.h $(US_PSP_GEN)/us_formats.h
	@def() { sed -n "s/^#define $$1 \([0-9]*\)u$$/\1/p" "$$2"; }; \
	b=$(US_PSP_GEN)/us_budget.h; \
	ram=$$(def US_BUDGET_APP_RAM_BYTES $$b) heap=$$(def US_BUDGET_LIBC_HEAP_BYTES $$b); \
	stack=$$(def US_BUDGET_THREAD_US_MAIN_STACK_BYTES $$b) before=$$(def US_BUDGET_BEFORE_POOL_BYTES $$b); \
	image=$$(def US_BUDGET_CODE_IMAGE_MAX_BYTES $$b) plan=$$(def US_BUDGET_POOL_BLOCKS $$b); \
	block=$$(def US_FORMATS_META_BLOCK $(US_PSP_GEN)/us_formats.h); \
	set -- $$($(US_PSP_BIN)/psp-size $< | awk 'NR == 2 { print $$1, $$2, $$3 }'); \
	[ -n "$$ram" ] && [ -n "$$plan" ] && [ -n "$$block" ] && [ $$# -eq 3 ] || { echo "$<: no budget or no size"; exit 1; }; \
	pool=$$(( (ram - heap - stack - (before - image - heap) - $$1 - $$2 - $$3) / block )); \
	[ "$$pool" -ge "$$plan" ] || \
		{ echo "$<: its image leaves $$pool pool blocks, below the planned $$plan (INV-MEM-4, ruling LR-301)"; exit 1; }; \
	echo "$(US_PSP_NAME): its image leaves $$pool pool blocks, the boot takes the planned $$plan (ruling LR-301)"; \
	touch $@
endif
