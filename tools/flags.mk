# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The C flag sets of the runtime (docs/design/style.md section 3, C-WARN-1), in one place: the
# warning set both compilers take, the PSP flags (psp-gcc of the pinned PSPDEV release) and the host
# flags (Apple clang: the same warnings plus the sanitizers of the host tests). Included by psp.mk
# (the engine's PSP build) and engine-check.mk (the generated code and the host tests), so its refusal of make 3.x below
# covers every engine build.

# GNU make 4 or later (ruling LR-79): Apple's make 3.81 keeps whole-second mtimes, so a source edited within the second
# of its object's build is not rebuilt. tools/versions.toml [brew] make is Homebrew's, run as gmake (the top Makefile
# and tools/check.sh call it themselves).
ifneq ($(filter 3.%,$(MAKE_VERSION)),)
$(error GNU make $(MAKE_VERSION) keeps whole-second mtimes (ruling LR-79): run gmake (tools/versions.toml [brew] make, tools/setup.sh --install))
endif

US_WARN := -Wall -Wextra -Werror -Wshadow -Wconversion -Wsign-conversion -Wdouble-promotion \
	-Wfloat-conversion -Wvla -Wstrict-prototypes -Wmissing-prototypes -Wold-style-definition -Wundef \
	-Wswitch-enum -Wimplicit-fallthrough -Wformat=2 -Wnull-dereference -Wcast-align \
	-Wframe-larger-than=2048
US_PSP_FW := 660
US_PSP_CFLAGS := -std=c11 -O2 -G0 $(US_WARN) -fno-common -fstack-usage -fcallgraph-info=su \
	-isystem $(PSPDEV)/psp/sdk/include -D_PSP_FW_VERSION=$(US_PSP_FW)
US_HOST_SDK := $(shell xcrun --show-sdk-path 2>/dev/null)
US_HOST_CFLAGS := -std=c11 -O1 -g $(US_WARN) -fno-common $(if $(US_HOST_SDK),-isysroot $(US_HOST_SDK)) \
	-fsanitize=address,undefined -fno-sanitize-recover=all
