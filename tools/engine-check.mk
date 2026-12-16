# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The runtime's C as the gate checks it before the engine has a build of its own (Stage 3): today the
# generated code (engine/src/gen/, engine/src/base/us_errors.{h,c}), base's compiler macros and the
# host tests engine/tests/test_<m>.c (test_gen.c is T-CODEC's C side).
#
#   make -f tools/engine-check.mk OUT=<dir> psp    every engine/src/**/*.c by psp-gcc with the PSP flag
#                                                  set and -fanalyzer (the gate's analyze step), warning-free
#   make -f tools/engine-check.mk OUT=<dir> graph  every engine/src/**/*.c by psp-gcc with the PSP flag
#                                                  set and -fno-inline: the call graphs and frame sizes
#                                                  (<dir>/graph/**/*.ci) lint.py thr and stack read
#   make -f tools/engine-check.mk OUT=<dir> host   one <dir>/host/test_<m> per engine/tests/test_<m>.c
#                                                  by Apple clang with the host flags and sanitizers, and
#                                                  <dir>/host/compile_commands.json
#   make -f tools/engine-check.mk OUT=<dir> tidy   clang-tidy (engine/.clang-tidy) over that database
#   make -f tools/engine-check.mk tidy-psp         clang-tidy over every PSP-side source as the PSP
#                                                  sees it: --target=mipsel-unknown-elf with the PSPSDK
#                                                  and newlib headers (the style.md known gap: it parses)
#
# clang-tidy runs once per source (its checks are each translation unit's: misc-no-recursion's call graph too), so
# `make -j` runs them side by side; a finding fails its source's run and the target.
#
# A new engine source joins by existing: the lists are globs. Every object depends on the headers it
# includes (-MMD -MP depfiles), on the flag set and on this file, so an incremental build is a correct
# one; the gate still builds from an empty OUT.

US_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))..)
PSPDEV ?= $(HOME)/pspdev
include $(US_ROOT)/tools/flags.mk

OUT ?= $(US_ROOT)/build/engine-check
US_SRCS := $(sort $(wildcard $(US_ROOT)/engine/src/*/*.c $(US_ROOT)/engine/src/*/psp/*.c))
US_HOST_SRCS := $(sort $(wildcard $(US_ROOT)/engine/src/*/*.c $(US_ROOT)/engine/src/*/host/*.c))
US_TESTS := $(sort $(wildcard $(US_ROOT)/engine/tests/test_*.c))
US_INC := -I$(US_ROOT)/engine/src
CLANG_TIDY ?= clang-tidy

.PHONY: psp graph host tidy tidy-psp
.DEFAULT_GOAL := host

# what every object is built from besides its source and the headers its depfile names
US_MAKEFILES := $(US_ROOT)/tools/flags.mk $(US_ROOT)/tools/engine-check.mk
US_DEPFLAGS := -MMD -MP
US_PSP_OBJS := $(patsubst $(US_ROOT)/%.c,$(OUT)/psp/%.o,$(US_SRCS))
US_GRAPH_OBJS := $(patsubst $(US_ROOT)/%.c,$(OUT)/graph/%.o,$(US_SRCS))

psp: $(US_PSP_OBJS)

$(OUT)/psp/%.o: $(US_ROOT)/%.c $(US_MAKEFILES)
	@mkdir -p $(dir $@)
	$(PSPDEV)/bin/psp-gcc $(US_PSP_CFLAGS) -fanalyzer $(US_DEPFLAGS) $(US_INC) -c $< -o $@

# without inlining every source call is an edge of the call graph (docs/design/style.md C-THR-2, C-VLA-1)
graph: $(US_GRAPH_OBJS)

$(OUT)/graph/%.o: $(US_ROOT)/%.c $(US_MAKEFILES)
	@mkdir -p $(dir $@)
	$(PSPDEV)/bin/psp-gcc $(US_PSP_CFLAGS) -fno-inline $(US_DEPFLAGS) $(US_INC) -c $< -o $@

# one test program per engine/tests/test_<m>.c, linked with every host-compilable engine source
US_HOST_OBJS := $(patsubst $(US_ROOT)/%.c,$(OUT)/host/%.o,$(US_HOST_SRCS))
US_TEST_OBJS := $(patsubst $(US_ROOT)/%.c,$(OUT)/host/%.o,$(US_TESTS))
host: $(patsubst $(US_ROOT)/engine/tests/%.c,$(OUT)/host/%,$(US_TESTS)) $(OUT)/host/compile_commands.json

$(OUT)/host/%.o: $(US_ROOT)/%.c $(US_MAKEFILES)
	@mkdir -p $(dir $@)
	clang $(US_HOST_CFLAGS) $(US_DEPFLAGS) $(US_INC) -c $< -o $@

$(OUT)/host/%: $(OUT)/host/engine/tests/%.o $(US_HOST_OBJS)
	clang $(US_HOST_CFLAGS) $^ -o $@

# the compilation database clang-tidy reads: every host source with the host flags
$(OUT)/host/compile_commands.json: $(US_HOST_SRCS) $(US_TESTS) $(US_MAKEFILES)
	@mkdir -p $(dir $@)
	{ echo '['; for f in $(US_HOST_SRCS) $(US_TESTS); do \
		printf '{"directory": "%s", "file": "%s", "command": "clang %s %s -c %s"},\n' \
			'$(US_ROOT)' "$$f" '$(strip $(US_HOST_CFLAGS))' '$(US_INC)' "$$f"; \
	done | sed '$$ s/,$$//'; echo ']'; } > $@

# one phony target per source and side (tidy/host/<path>, tidy/psp/<path>)
US_TIDY_HOST := $(patsubst $(US_ROOT)/%,tidy/host/%,$(US_HOST_SRCS) $(US_TESTS))
US_TIDY_PSP := $(patsubst $(US_ROOT)/%,tidy/psp/%,$(US_SRCS))
.PHONY: $(US_TIDY_HOST) $(US_TIDY_PSP)

tidy: $(US_TIDY_HOST)
$(US_TIDY_HOST): tidy/host/%: $(US_ROOT)/% $(OUT)/host/compile_commands.json
	$(CLANG_TIDY) -p $(OUT)/host --quiet $<

US_PSP_TIDY_FLAGS := --target=mipsel-unknown-elf -std=c11 -isystem $(PSPDEV)/psp/sdk/include \
	-isystem $(PSPDEV)/psp/include -D_PSP_FW_VERSION=$(US_PSP_FW) $(US_INC)
tidy-psp: $(US_TIDY_PSP)
$(US_TIDY_PSP): tidy/psp/%: $(US_ROOT)/%
	$(CLANG_TIDY) --config-file=$(US_ROOT)/engine/.clang-tidy --quiet $< -- $(US_PSP_TIDY_FLAGS)

-include $(patsubst %.o,%.d,$(US_PSP_OBJS) $(US_GRAPH_OBJS) $(US_HOST_OBJS) $(US_TEST_OBJS))
