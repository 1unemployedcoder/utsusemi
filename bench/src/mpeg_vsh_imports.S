# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
# Import stubs for path B of the video bench (EBOOT subahibi_vnal). The library "sceMpeg"
# is provided there by flash0:/kd/mpeg_vsh.prx, which also exports sceMpegGetAvcNalAu
# (not in the pspsdk stubs). All sceMpeg imports of this EBOOT are listed here, in one
# table, instead of linking libpspmpeg.a: two stub tables for one library would make
# psp-fixup-imports refuse the ELF. NIDs as in pspsdk's libpspmpeg.a and PMPlayer
# Advance's libmpeg/sceMpeg.S.
	.set noreorder

#include "pspimport.s"

	IMPORT_START	"sceMpeg",0x00090000
	IMPORT_FUNC	"sceMpeg",0x682A619B,sceMpegInit
	IMPORT_FUNC	"sceMpeg",0x874624D6,sceMpegFinish
	IMPORT_FUNC	"sceMpeg",0xC132E22F,sceMpegQueryMemSize
	IMPORT_FUNC	"sceMpeg",0xD8C5F121,sceMpegCreate
	IMPORT_FUNC	"sceMpeg",0x606A4649,sceMpegDelete
	IMPORT_FUNC	"sceMpeg",0x167AFD9E,sceMpegInitAu
	IMPORT_FUNC	"sceMpeg",0x0E3C2E9D,sceMpegAvcDecode
	IMPORT_FUNC	"sceMpeg",0xCF3547A2,sceMpegAvcDecodeDetail2
	IMPORT_FUNC	"sceMpeg",0x11F95CF1,sceMpegGetAvcNalAu
