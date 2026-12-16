#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The Check 3 program in PPSSPPHeadless's software renderer (ADR-0016), in smoke mode: one natural run of every item
# the emulator can run, a run of item 5 on a package whose movie the emulator decodes, then seeded runs that each
# replace one measurement (seed.txt) so that every verdict path is exercised for its stated reason, and the owner's
# pages driven by scripted presses (pad.txt: the ready page, every answer key, SQUARE's replay of a sound and of
# pictures, the sleep page's skip) in both orders of his items, with seeded runs of a page that ignores its keys, of a
# replay that plays nothing, of a sample that runs before its page and of a SAS attack left unrun, which must fail for
# that reason. What he would hear and see is measured, not counted: every sound sample's output RMS and every picture's
# cover of its place on screen (sense.c), the soft edge's motion (never back towards the old picture) and every
# effect's change against its plain picture, with seeded runs of a silent output, of a background placed without its
# facts (its corner at the centre: the second PSP run's soft edge) or by its stored size (a picture not stored at
# canvas scale lands off its place: the second PSP run's diffusion and warp cells), of every id walked as a picture of
# its own (the fourth PSP run's soft edge between one picture's chain levels, item 2's twin backdrops), of a cut instead
# of a wipe, of a banded rule ramp (the fifth PSP run's flickering soft edge) and of warp cells that draw nothing.
# Item 6's marker of a sleep that powered the PSP off is read by the next run (an earlier run's results and marker
# staged into results/), and a marker whose run ended by HOME is not. Each run must finish (c3.done=1, no c3.panic)
# and hold every expected line; a case run with EXPECT_FAIL set passes only when it fails with that text.
#
#   engine/hwtest/smoke.sh <card folder> <work dir> <movie package> <shifted package>
#
# The card folder is the Makefile's smoke staging: EBOOT.PBP, the synthetic media, the synthetic package in package/
# and its frames file. The movie package is the video smoke's (engine/tests/psp/video/package.py: our muxer's movie
# with a synthetic track); the shifted package is the synthetic one with its second picture set (`utsusemi convert
# --synthetic --shifted`); a case run with PKG_OVERRIDE set takes that package's pack files instead, one run with PAD
# set gets those lines as its pad.txt, one with RESULTS set gets that folder's files in its results/ first (the newest
# check3_*.txt is the run's own), one with ABSENT set fails when that file beside the EBOOT is there after the run. Each
# run gets its own HOME, so the emulated Memory Stick is <work>/<case>/home/.ppsspp; the owner's PPSSPP data is never
# touched.
set -euo pipefail

card="$1"
work="$2"
movies="$3"
shifted="$4"
root="$(cd "$(dirname "$0")/../.." && pwd)"
headless="$root/.tools/ppsspp/PPSSPPHeadless"
[[ -x "$headless" ]] || { echo "check3 smoke: $headless missing (run tools/build-ppsspp-headless.sh)"; exit 1; }
mkdir -p "$work"
work="$(cd "$work" && pwd)"
failures=0

# run_case <name> <timeout s> <select> <seed lines, ';'-separated or empty> <expected line>...
run_case() {
    local name="$1" timeout_s="$2" select="$3" seeds="$4"
    shift 4
    local dir="$work/$name"
    local game="$dir/home/.ppsspp/PSP/GAME/utsusemi_check3"
    rm -rf "$dir"
    mkdir -p "$game"
    cp -R "$card"/* "$game/"
    if [[ -n "${PKG_OVERRIDE:-}" ]]; then
        rm -f "$game/package/"*
        cp "$PKG_OVERRIDE"/*.usp "$game/package/"
    fi
    printf '%s\n' "$select" > "$game/select.txt"
    if [[ -n "$seeds" ]]; then
        tr ';' '\n' <<< "$seeds" > "$game/seed.txt"
    fi
    if [[ -n "${PAD:-}" ]]; then
        printf '%s\n' "$PAD" > "$game/pad.txt"
    fi
    if [[ -n "${LINK:-}" ]]; then
        printf '%s\n' "$LINK" > "$game/link.txt"
    fi
    if [[ -n "${DATA:-}" ]]; then # a link run's data folder on a second root (empty, or with the package moved there)
        mkdir -p "$dir/home/.ppsspp/PSP/GAME/$DATA"
        if [[ -n "${DATA_PKG:-}" ]]; then
            mv "$game/package" "$dir/home/.ppsspp/PSP/GAME/$DATA/package"
        fi
    fi
    if [[ -n "${RESULTS:-}" ]]; then
        mkdir -p "$game/results"
        cp "$RESULTS"/* "$game/results/"
    fi
    set +e
    HOME="$dir/home" "$headless" --graphics=software --timeout="$timeout_s" "$game/EBOOT.PBP" > "$dir/headless.log" 2>&1
    local rc=$?
    set -e
    local res
    res="$(find "$game/results" -name 'check3_*.txt' 2> /dev/null | sort | tail -n 1)"
    local why=""
    if [[ $rc -ne 0 ]]; then why="PPSSPPHeadless exit code $rc"; fi
    if /usr/bin/grep -q '^TIMEOUT' "$dir/headless.log"; then why="timed out after ${timeout_s}s"; fi
    if [[ -z "$why" && -z "$res" ]]; then why="no result file"; fi
    if [[ -z "$why" ]] && /usr/bin/grep -q '^c3.panic=' "$res"; then why="$(/usr/bin/grep '^c3.panic=' "$res")"; fi
    if [[ -z "$why" ]] && ! /usr/bin/grep -qx 'c3.done=1' "$res"; then why="the run did not finish"; fi
    if [[ -z "$why" && -n "${ABSENT:-}" && -e "$game/$ABSENT" ]]; then why="$ABSENT is still there"; fi
    local e
    for e in "$@"; do
        if [[ -z "$why" ]] && ! /usr/bin/grep -qxF "$e" "$res"; then
            # awk, not grep: a key the run never wrote is a failure to name, not a pipeline that ends the script
            why="expected '$e', got '$(awk -v k="${e%%=*}" 'index($0, k "=") == 1 { print; exit }' "$res")'"
        fi
    done
    if [[ -n "${EXPECT_FAIL:-}" ]]; then
        if [[ "$why" == *"$EXPECT_FAIL"* ]]; then
            echo "check3 smoke $name: ok, fails as seeded: $why"
        else
            echo "check3 smoke $name: FAIL: the seeded failure \"$EXPECT_FAIL\" did not show (got: ${why:-no failure})"
            failures=$((failures + 1))
        fi
    elif [[ -n "$why" ]]; then
        echo "check3 smoke $name: FAIL: $why"
        tail -n 5 "$dir/headless.log"
        failures=$((failures + 1))
    else
        echo "check3 smoke $name: ok, $(wc -l < "$res" | tr -d ' ') result lines, $# expectations met"
    fi
}

# A link run (rulings LR-162, LR-178): the Mac's entry list (link.txt here, argv[1] `link=...` over PSPLink) runs only
# its automatic entries, the owner's refused; item 12's pairs drawn as adjacent frames in rounds, quiet (the mixer item
# 11 started parked) then beside the load, each pair's differences written with their interval (ruling LR-191: each
# pair's two orders in alternate rounds), its cases and its estimator checked; at the end the program stops its load,
# gives back everything it holds (no thread of its module left, the user partition as before boot) and would unload
# itself (the emulator, which has no PSPLink, ends the run there instead).
LINK="11 12 7" run_case link 600 "" "" c3.link=1 c3.link.refused=7 "c3.run.order=11 12" c3.item12.branch=recorded \
    c3.item12.rounds.quiet=2 c3.item12.rounds.load=4 c3.item12.cluts.loads=1024 c3.item12.tiles.binds=36 \
    c3.item12.rebind.binds=144 c3.item12.rebind.sprites=144 c3.item12.tiles.sprites=144 c3.item12.thin.sprites=6528 \
    c3.item12.thin.binds=36 c3.item12.tiles_al.sprites=144 c3.item12.tiles_al.binds=36 c3.item12.tiles_al.px=391680 \
    c3.item12.tiles_min.px=391680 c3.item12.tiles_min.texels=1566720 c3.item12.tiles_min.binds=120 \
    c3.item12.tiles_min.sprites=240 c3.item12.tiles.texels=391680 c3.item12.t8.loads=3 \
    c3.item12.big.binds=3 c3.item12.t8.binds=12 c3.item12.tiles.px=391680 c3.item12.big_half.px=195840 \
    c3.item12.clear.px=1044480 c3.item12.copy.px=391680 c3.item12.d.load.bind.cases=rebind-tiles \
    c3.item12.d.load.tile.cases=tiles-empty c3.item12.d.load.align.cases=tiles-tiles_al \
    c3.item12.d.load.minify.cases=tiles_min-tiles c3.item12.design=pass c3.item12.crossover=pass \
    c3.item12.d.load.px.n=4 c3.item12.d.quiet.px.n=2 c3.load.hushed=parked c3.load.unhushed=US_OK \
    c3.link.stop.mixer=halted \
    c3.link.stop.reader=stopped "c3.link.stop.loader=files closed" "c3.link.ge=drained, callbacks off" \
    c3.link.mpeg_term=US_OK c3.link.snd_term=US_OK c3.link.files_open=0 c3.link.term=US_OK c3.link.threads_left=0 c3.link.threads_gone=pass \
    c3.link.mem_back=pass c3.link.end=unloaded

# The end's checks, each seeded to fail for its reason: a block sys did not give (the partition not as before boot), a
# thread started after sys's sweep (left: the program parks), the load given no time to stop (parked, the load asked
# to stop).
EXPECT_FAIL="expected 'c3.link.mem_back=pass', got 'c3.link.mem_back=fail'" LINK="9" \
    run_case link_seed_leak 300 "" "c3.link.leak=1" c3.link.mem_back=pass
EXPECT_FAIL="expected 'c3.link.threads_gone=pass', got 'c3.link.threads_gone=fail'" LINK="9" \
    run_case link_seed_stray 300 "" "c3.link.stray=1" c3.link.threads_gone=pass
EXPECT_FAIL="expected 'c3.link.stop.mixer=halted', got 'c3.link.stop.mixer=still running'" LINK="12" \
    run_case link_seed_stop 600 "" "c3.link.stop_wait_ms=0" c3.link.stop.mixer=halted

# Item 12's own checks, each seeded to fail for its reason (ruling LR-191): a case that draws one tile more than its
# pair's other (its pixels differ where the pair measures blending alone), an estimator that pools a pair's two orders
# (a first frame's order effect then moves its interval).
EXPECT_FAIL="expected 'c3.item12.design=pass', got 'c3.item12.design=fail'" LINK="12" \
    run_case item12_seed_design 600 "" "c3.item12.seed.extra=1" c3.item12.design=pass
EXPECT_FAIL="expected 'c3.item12.crossover=pass', got 'c3.item12.crossover=fail'" LINK="12" \
    run_case item12_seed_pooled 600 "" "c3.item12.seed.pooled=1" c3.item12.crossover=pass

# A previous program's SRC channel still reserved (seeded): snd's init fails, is recorded with its raw code and what it
# took is given back; the items that need the mixer are skipped, the run ends as a link run does (ruling LR-178: the
# bench's first try asserted in load.c on its US_E_MODULE_LOAD).
LINK="12" run_case snd_fail 300 "" "c3.load.src_held=1" c3.link=1 c3.load.snd_init=US_E_CODEC_INIT \
    c3.load.snd_term=US_OK "c3.item12=skipped: no mixer for the load (snd init failed)" c3.item12.branch=open \
    c3.link.end=unloaded

# A link run whose data folder holds nothing (ruling LR-169: the PSP's first link run asserted in the load's reader with
# no file on its data folder): no package, no reader, the media from the run's own folder, item 12 measured.
LINK=$'12\ndata ms0:/PSP/GAME/utsusemi_none' DATA=utsusemi_none run_case link_empty 600 "" "" c3.link=1 \
    "c3.pkg=no converted package in package/ (pack: US_E_IO_OPEN)" c3.load.media=sasloop.vag \
    "c3.load.reader_file=none: the data folder holds no c3pack.bin or EBOOT.PBP of a chunk" c3.item12.branch=recorded \
    c3.link.stop.loader=none c3.link.mem_back=pass c3.link.end=unloaded

# A link run whose package lies on a second root (the PSP's card folder beside the Mac's): the package read from there.
LINK=$'12\ndata ms0:/PSP/GAME/utsusemi_data' DATA=utsusemi_data DATA_PKG=1 run_case link_data 600 "" "" c3.link=1 \
    c3.pkg.root=ms0:/PSP/GAME/utsusemi_data/package/ c3.load.media=sasloop.vag c3.item12.branch=recorded

# Item 13 over the link (ruling LR-188): the SAS end flag after a key-off at once of a stereo looping clip (the mixer's
# stop of a channel), the flags of a keyed loop and of a key-on, a release's and a one-shot's, snd driven from the main
# thread; and after item 11, whose title load runs the mixer: parked for it, then let go on. Seeded: no flag after the
# key-off at once, flags up while keyed on and after a key-on, a release's and a one-shot's flag off their grains; each
# selects 13B for its reason. PPSSPP is no hardware verdict: the PSP decides (check3.md).
LINK="13" run_case link13 300 "" "" c3.link=1 "c3.run.order=13" c3.item13.reinit=US_OK c3.item13.at_once=pass \
    c3.item13.at_once.l.grain=1 c3.item13.at_once.r.grain=1 c3.item13.at_once.computed_grain=1 c3.item13.rekey=pass \
    c3.item13.release=pass c3.item13.release.computed_grain=4 c3.item13.keyed=pass c3.item13.oneshot=pass \
    c3.item13.branch=13A c3.link.end=unloaded
LINK="11 13" run_case link13_mixer 300 "" "" "c3.run.order=11 13" c3.load.hushed=parked c3.item13.at_once=pass \
    c3.item13.branch=13A c3.load.unhushed=US_OK c3.link.stop.mixer=halted c3.link.end=unloaded
LINK="13" run_case seed13 300 "" "c3.item13.at_once.l.grain=0" c3.item13.at_once=fail \
    "c3.item13.at_once.why=the end flags came in grains 0 and 1 after the key-off (0: not within 8), not within 1 of grain 1" \
    c3.item13.rekey=pass c3.item13.branch=13B \
    "c3.item13.why=no end flag in time after a key-off at once: the mixer ends such a voice at its computed end"
LINK="13" run_case seed13b 300 "" "c3.item13.rekey.flags=3;c3.item13.keyed.flags=1" c3.item13.at_once=pass \
    c3.item13.rekey=fail c3.item13.keyed=fail c3.item13.branch=13B \
    "c3.item13.why=a flag up while keyed on or after a key-on: flags read from the grain after a key-on"
LINK="13" run_case seed13c 300 "" "c3.item13.release.r.grain=6;c3.item13.oneshot.ended_off_by_grains=2" \
    c3.item13.at_once=pass c3.item13.release=fail c3.item13.oneshot=fail c3.item13.branch=13B \
    "c3.item13.why=the release's flag off its grain: the host model takes the measured grain; the one-shot's flag off its grain: the host model takes the measured grain"

# The natural run: every item the emulator runs, in the whole run's order (the owner's items after the first three
# and before the automatic ones, whose load comes on again and whose package reads on after item 6's suspend and
# resume). PPSSPP has no texture cache, so the in-place filter differs from the banded one (4B); it cannot suspend
# and has no owner (6B, the dialog skipped); it keeps the 2 MiB eDRAM; its savedata utility takes 17 frames a request,
# within the wait bound (11A; the PSP decides).
run_case natural 900 "10 9 reg 6 7 8 2 1 4 3 5 11" "" \
    "c3.mode=smoke (PPSSPP: reduced counts, owner steps skipped; not hardware numbers)" \
    "c3.run.order=10 9 reg 6 7 8 2 1 4 3 5 11" "c3.ready=skipped: smoke mode (no owner; pad.txt scripts one)" \
    c3.item6.resume=US_OK c3.item6.volatile_released=1 "c3.load.sounds=on again after the owner's items" \
    c3.item7.c.attack_rose=1 c3.stale_page_reads=0 c3.load.fresh=US_OK \
    c3.item7.b.loop_seam.heard=pass c3.item7.b.loop_seam.decode_errors=0 c3.item7.d.banding.v1.seen=pass \
    c3.item7.d.banding.v1.moved=pass c3.item7.d.banding.v2.moved=pass c3.item7.d.banding.v1.monotone=pass \
    c3.item7.d.banding.v2.monotone=pass c3.item7.f.cells.v1.seen=pass \
    c3.item7.f.cells.v1.applied=pass c3.item7.f.cells.v3.applied=pass \
    "c3.item7.variant=none: the package has no diffused variant of a background" \
    c3.item2.backdrops.distinct=pass c3.item2.b0.seen=pass c3.item2.b2.seen=pass c3.item7.e.icon_rows=pass \
    c3.item7.e.entry_icon=pass \
    c3.sense.listened=5 c3.sense.unheard=0 c3.sense.looked=9 c3.sense.unseen=0 c3.sense.moving=2 c3.sense.still=0 \
    c3.item10.avcodec=US_OK c3.item10.reference=ok c3.item10.n5=pass c3.item10.n6=pass c3.item10.branch=10A \
    c3.item9.edram_4mib=fail c3.item9.branch=recorded \
    reg.ge.copy_texsync=pass reg.ge.dither_off=pass reg.ge.alias_alpha=pass reg.ge.t4_palette16=pass \
    reg.ge.modulate.colour.as_ppsspp=pass reg.ge.modulate.alpha.as_ppsspp=pass reg.ge.half_texel=pass \
    reg.ge.nearest_centre=pass reg.ge.half_texel_band=pass reg.ge.half_texel_band.strips64_bad_px=0 \
    reg.ge.scissor_band=pass reg.ge.luma0=pass reg.ge.luma1=pass reg.ge.luma2=pass \
    reg.ge.block_first=pass reg.ge.block_reuse=pass reg.snd.reinit=US_OK reg.snd.end_flag=pass \
    reg.snd.pcm_invalidate=pass reg.io.read_coherence=pass \
    reg.ge.blend.reverse_subtract=pass reg.ge.blend.other_dst=pass reg.ge.blend.one_minus_other_dst=pass \
    reg.ge.blend.other_src=pass reg.ge.tex_add.colour=pass reg.ge.tex_add.alpha=pass reg.ge.scissor_mid_list=pass \
    reg.ge.rounding.colour=pass reg.ge.rounding.alpha=pass reg.ge.t32_bilinear=pass \
    "reg.ge.t32_bilinear.order=after the palette" reg.ge.rotated=pass reg.ge.rotated_cut=pass \
    reg.ge.copy_after_draw=pass "reg.mp3.repeat=the same frames after a reset" reg.mp3.mono=pass \
    "reg.mp3.mono.layout=stereo, both channels equal" reg.mp3.seek=fail reg.mp3.loop_seam=fail \
    "c3.pkg=package/ opened" "c3.load.streams=one looping music stream of the package, on two channels" \
    c3.io.firmware_open_files=10 c3.io.open_files_max=6 c3.io.descriptors=6 \
    c3.item2.g.error=pass c3.item2.c.error=pass c3.item2.masked.error=pass c3.item2.pairs=both \
    c3.item3.frames=1 c3.item3.keys_unresolved=0 c3.item3.f0=pass c3.item3.branch=3A c3.item5.movies=1 \
    c3.item1.w3.parity=pass c3.item1.w5.parity=pass c3.item1.w7.parity=pass c3.item1.w9.parity=pass \
    c3.item1.w15.parity=pass c3.item1.w37.parity=pass c3.item1.w75.parity=pass c3.item1.w193.parity=pass \
    c3.item1.branch=1A \
    c3.item11.save.err=US_OK c3.item11.present.err=US_OK c3.item11.missing.err=US_E_SAVE_NO_DATA \
    c3.item11.dropped_vblanks=0 c3.item11.load=pass c3.item11.branch=11A \
    c3.item7.unanswered=6 c3.item7.branch=open \
    c3.item8.throughput=pass c3.item8.branch=8A \
    c3.item4.a.bitexact=fail c3.item4.branch=4B \
    "c3.item6.a1.sleep=skipped: smoke mode (PPSSPPHeadless cannot suspend)" "c3.item6.branch=6B/6B" \
    "c3.item6.a.vram_kept=skipped: no sleep happened: VRAM unknown, the default 6B stays" \
    "c3.item6.b=skipped: smoke mode (dialogs need the owner)"

# Item 5 on the video smoke's package: our muxer's movie on its track decodes in the emulator (the synthetic package's
# few-frame movie does not).
PKG_OVERRIDE="$movies" run_case movie 600 "5" "" \
    c3.item5.m0.late=pass c3.item5.m0.decode=pass c3.item5.m0.av=pass c3.item5.m0.track=1 c3.item5.branch=5A

# Item 2 on the second picture set: the pictures on which PPSSPP measured class G at 3 LSB from the exact mix while its
# colour passes rounded down without the blend product's lift (ruling LR-70; render.md section 9).
PKG_OVERRIDE="$shifted" run_case shifted 300 "2" "" \
    c3.item2.pairs=both c3.item2.g.error=pass c3.item2.c.error=pass c3.item2.masked.error=pass

# Seeded runs: one replaced measurement each, its verdict and branch for the stated reason.
run_case seed10 300 "10" "c3.item10.n5.round_us_max=25000" \
    c3.item10.n5.round_us_max=25000 c3.item10.n5=fail "c3.item10.n5.why=round 25000 us > 20000 us" \
    c3.item10.branch=10B
run_case seed10b 300 "10" "c3.item10.n6.mismatched_frames=3" \
    c3.item10.n5=pass c3.item10.n6=fail "c3.item10.n6.why=3 frames differ from the decode alone" \
    c3.item10.branch=10A "c3.item10.why=5 decoders bit-exact within the round time: the limit becomes 5 (6 failed)"
run_case seed9 300 "9" "c3.item9.size_after=4194304;c3.item9.upper_ok=1" \
    c3.item9.edram_4mib=pass c3.item9.branch=recorded \
    "c3.item9.why=4 MiB works: a known reserve; the design keeps the 2 MiB map"
run_case seed8 300 "8" "c3.item8.random.milli_mib_s=9000;reg.io.read_coherence.bad_chunks=2" \
    c3.item8.throughput=pass c3.item8.branch=8A reg.io.read_coherence=fail
run_case seed8b 300 "8" "c3.item8.random.milli_mib_s=7500" \
    c3.item8.throughput=fail c3.item8.branch=8B \
    "c3.item8.why=random 64 KiB reads at 7.500 MiB/s < 7.740; below 8: re-run the working-set and preload checks"
# Item 1 (ruling LR-179): a cost over its width's price (W 9 with a transition: the wide line plus its margin); the
# wide bound with the GE's rounding (W 15 at it passes, W 193 above it fails); the narrow bound (W 7); an output unlike
# the exact-GE model's (one image's CRC) fails its width's parity and error.
run_case seed1 600 "1" \
    "c3.item1.w9.t1.cost_p99_us=6500;c3.item1.w193.err_max_milli=30000;c3.item1.w15.err_max_milli=24000;c3.item1.w7.err_max_milli=4000" \
    c3.item1.w9.t1.cost=fail "c3.item1.w9.t1.cost.why=p99 6500 us > 5931 us" c3.item1.w193.error=fail \
    c3.item1.w15.err_max_bound_milli=24000 c3.item1.w15.error=pass c3.item1.w7.error=fail c3.item1.branch=1B
run_case seed1p 600 "1" "c3.item1.w15.img2.crc=1" c3.item1.w15.parity=fail \
    "c3.item1.w15.parity.why=images 2 unlike the exact-GE model's output" c3.item1.w15.error=fail \
    "c3.item1.w15.error.why=max 18000 milli-LSB (bound 24000), unlike the exact-GE model's output" c3.item1.w9.parity=pass \
    c3.item1.branch=1B
run_case seed1a 600 "1" "$(for w in 3 5 7 9 15 37 75 193; do
    printf 'c3.item1.w%s.err_mean_milli=0;c3.item1.w%s.err_max_milli=0;c3.item1.w%s.t0.cost_p99_us=0;c3.item1.w%s.t1.cost_p99_us=0;' \
        "$w" "$w" "$w" "$w"
done)" c3.item1.branch=1A
run_case seed4 300 "4" "c3.item4.a.bad_px=0" c3.item4.a.bitexact=pass c3.item4.branch=4A
run_case seed6 300 "6" "c3.item6.a1.suspended=1;c3.item6.a1.vram_changed_regions=0;c3.item6.a1.volatile_changed=0" \
    c3.item6.a.vram_kept=pass c3.item6.a.volatile_kept=pass "c3.item6.branch=6A/6A" c3.item6.volatile_released=1
run_case seed6b 300 "6" "c3.item6.a1.suspended=1;c3.item6.a1.vram_changed_regions=2;c3.item6.a1.volatile_changed=0" \
    c3.item6.a.vram_kept=fail "c3.item6.branch=6B/6A"
run_case seed6c 300 "6" "c3.item6.a2.suspended=1;c3.item6.a2.vram_changed_regions=0" \
    "c3.item6.a1.result=no suspend with volatile memory locked: the lock released, asked again" \
    c3.item6.a.vram_kept=pass "c3.item6.branch=6A/6B"
run_case seedreg 300 "reg" "reg.ge.dither_off.bad_px=5;reg.ge.modulate.alpha.as_ppsspp=0;reg.snd.attack.pace_permille=900" \
    reg.ge.dither_off=fail reg.ge.modulate.alpha.as_ppsspp=fail reg.snd.attack=fail reg.ge.copy_texsync=pass
run_case seedreg2 300 "reg" \
    "reg.ge.blend.reverse_subtract.bad_px=4;reg.ge.t32_bilinear.bad_px=3;reg.ge.half_texel_band.bad_px=3;reg.ge.rotated.edge_bad=2;reg.mp3.seek.bad_targets=0;reg.mp3.loop_seam.bad=0;reg.mp3.mono.unequal_samples=100;reg.dlg.free_kib=8192" \
    reg.ge.blend.reverse_subtract=fail reg.ge.t32_bilinear=fail reg.ge.half_texel_band=fail reg.ge.rotated=fail \
    reg.mp3.seek=pass reg.mp3.loop_seam=pass reg.mp3.mono=fail "reg.mp3.mono.layout=not stereo pairs" \
    "reg.dlg.card_full=recorded: the utility's raw code on a full card (US_E_SAVE_FULL's)"
run_case seed2 300 "2" "c3.item2.c.ns_px_milli=50000" \
    c3.item2.c.cost=fail "c3.item2.c.cost.why=class C over its box 50.000 ns/px > 49.492" c3.item2.branch=2B \
    "c3.item2.why=(a) a cost over the model's rate: the measured rates enter ir.cost"
run_case seed2b 300 "2" "c3.item2.g.lsb=5;c3.item2.c.ns_px_milli=0;c3.item2.masked.ns_px_milli=0" \
    c3.item2.g.error=fail c3.item2.branch=2B \
    "c3.item2.why=(b) class G beyond its bound: identical-alpha pairs go to class C"
run_case seed2a 300 "2" "c3.item2.c.ns_px_milli=0;c3.item2.masked.ns_px_milli=0;c3.item2.masked.lsb=3" \
    c3.item2.masked.error=pass c3.item2.branch=2A
run_case seed3 300 "3" "c3.item3.f0.ge_p99_us=15000" \
    c3.item3.f0=fail "c3.item3.f0.why=GE p99 15000 us (budget 14000), 0 dropped vblanks" c3.item3.branch=3B
run_case seed3b 300 "3" "c3.item3.f0.dropped_vblanks=2" c3.item3.f0=fail c3.item3.branch=3B
# Item 3 at a slow card's pace (the fifth PSP run skipped its first real frame: its cold pictures landed after the
# scene helper's tries of stalled frames): every read waits 150 ms while the real frames run, and the first draw waits
# for its pictures as long as they keep landing.
run_case seed3c 300 "3" "c3.item3.read_delay_us=150000" c3.item3.f0=pass c3.item3.branch=3A
run_case seed5 300 "5" "c3.item5.m0.late_frames=0;c3.item5.m0.decode_p99_us=6000;c3.item5.m0.av_p99_us=12000" \
    c3.item5.m0.late=pass c3.item5.m0.decode=pass c3.item5.m0.av=pass c3.item5.branch=5A
run_case seed5b 300 "5" "c3.item5.m0.late_frames=0;c3.item5.m0.decode_p99_us=25000;c3.item5.m0.av_p99_us=12000" \
    c3.item5.m0.decode=fail "c3.item5.m0.decode.why=decode p99 25000 us > 20000 us (or a picture failed or is missing)" \
    c3.item5.branch=5B
run_case seed5c 300 "5" "c3.item5.m0.late_frames=0;c3.item5.m0.decode_p99_us=6000;c3.item5.m0.av_p99_us=45000" \
    c3.item5.m0.av=fail "c3.item5.m0.av.why=|A/V offset| p99 45000 us > 40000 us (or no track clock)" c3.item5.branch=5B
run_case seed11 300 "11" "c3.item11.load_us=900000" c3.item11.load=pass c3.item11.branch=11A
run_case seed11b 300 "11" "c3.item11.load_us=1200000" c3.item11.load=fail \
    "c3.item11.load.why=the slowest load 1200000 us > 1000000 us" c3.item11.branch=11B
answers="c3.item7.b.loop_seam=0;c3.item7.b.mix=0;c3.item7.c.fade_answer=0;c3.item7.c.steep=0;c3.item7.f.diffusion=0;c3.item7.f.cells=1"
run_case seed7 300 "7" "$answers;c3.item7.d.banding=0" c3.item7.branch=designed "c3.item7.f.cells_px=12" \
    c3.item7.e.icon_rows=pass
# The save icon made from the page on screen, not the scene (what the first PSP runs' icon showed: a dark page with its
# green title, ruling LR-169): its own check fails.
EXPECT_FAIL="expected 'c3.item7.e.icon_rows=pass', got 'c3.item7.e.icon_rows=fail'" \
    run_case seed7_icon 300 "7" "$answers;c3.item7.e.from_page=1" c3.item7.e.icon_rows=pass
# The question's save removed and not written anew (the owner's Check 3 run of 2026-12-12: the list showed only its
# new-data entry, a white tile): the entry it asks about has not the scene's icon.
EXPECT_FAIL="expected 'c3.item7.e.entry_icon=pass', got 'c3.item7.e.entry_icon=fail'" \
    run_case seed7_entry 300 "7" "$answers;c3.item7.e.no_write=1" c3.item7.e.entry_icon=pass
run_case seed7b 300 "7" "$answers;c3.item7.d.banding=1" c3.item7.branch=changed \
    "c3.item7.why=(d) dithering in the ramp CLUT"
# What the owner hears and sees, seeded: the soft edge's wipe without its facts (the new picture's corner at the
# canvas centre, the quadrant of the second PSP run), the backgrounds placed by their stored size (with every id walked
# the synthetic chain's half-size level is picked, and lands off its place, as a picture stored at native resolution did
# on the PSP) and a silent output.
heard_seen=(c3.item7.b.loop_seam.heard=pass c3.item7.d.banding.v1.seen=pass c3.sense.unheard=0 c3.sense.unseen=0
    c3.item7.d.banding.v1.moved=pass)
EXPECT_FAIL="expected 'c3.item7.d.banding.v1.seen=pass', got 'c3.item7.d.banding.v1.seen=fail'" \
    run_case seed7_quadrant 300 "7" "c3.item7.d.facts=0" "${heard_seen[@]}"
EXPECT_FAIL="expected 'c3.item7.d.banding.v1.seen=pass', got 'c3.item7.d.banding.v1.seen=fail'" \
    run_case seed7_stored 300 "7" "c3.scene.facts_stored=1;c3.pkg.chain_walk=0" "${heard_seen[@]}"
EXPECT_FAIL="expected 'c3.item7.b.loop_seam.heard=pass', got 'c3.item7.b.loop_seam.heard=fail'" \
    run_case seed7_mute 300 "7" "c3.item7.mute=1" "${heard_seen[@]}"
# The motion and the effects seen, seeded: every id walked as a picture of its own (the first PSP runs: the soft edge
# from a background to its own smaller level, item 2's backdrops one picture twice), the soft edge as a cut, the soft
# edge on a banded ramp (the fifth PSP run's softness 15: its points went back to the old picture), the warp cells
# drawing nothing; each fails for that reason.
run_case seed7_chain 300 "7" "c3.pkg.chain_walk=0" c3.item7.d.banding.v1.moved=fail \
    "c3.item7.d.banding.v1.moved.why=the old and the new picture look the same: nothing visibly changed"
run_case seed7_cut 300 "7" "c3.item7.d.cut=1" c3.item7.d.banding.v1.moved=fail \
    "c3.item7.d.banding.v1.moved.why=the change's first frame already showed the new picture"
run_case seed7_banded 300 "7" "c3.item7.d.soft=15" c3.item7.d.banding.v1.moved=pass c3.item7.d.banding.v1.monotone=fail \
    "c3.item7.d.banding.v1.monotone.why=points went visibly back towards the old picture between samples: a flicker"
run_case seed7_cells 300 "7" "c3.item7.f.cells_strength=0" c3.item7.f.cells.v1.applied=fail \
    "c3.item7.f.cells.v1.applied.why=the effect did not visibly change the picture"
run_case seed2_chain 300 "2" "c3.pkg.chain_walk=0" c3.item2.backdrops.distinct=fail c3.item2.backdrops.same_pairs=1 \
    "c3.item2.backdrops.distinct.why=two backdrops are one picture (levels of one variant chain, or the same frame drawn)"
# Item 6 after a run that powered off in its locked sleep (that run's results end at the request, its marker stays):
# the answer recorded for (a), the locked sleep not asked again, the marker kept; and a marker whose run ended by HOME
# is no answer: removed, (a) asked again.
cold="$work/cold-results"
rm -rf "$cold"
mkdir -p "$cold"
printf '%s\n' c3.format=utsusemi-check3/1 "stage=51:item6 sleep with volatile memory locked" > "$cold/check3_20000101_000000.txt"
printf '%s\n' check3_20000101_000000.txt > "$cold/item6_sleep.txt"
RESULTS="$cold" run_case seed6_cold 300 "6" "" \
    "c3.item6.a1.cold_boot=the run check3_20000101_000000.txt powered off instead of sleeping while volatile memory was locked" \
    "c3.item6.a1.result=powered off instead of sleeping while volatile memory was locked (run check3_20000101_000000.txt)" \
    c3.item6.a.volatile_kept=fail c3.item6.volatile_released=1 "c3.item6.branch=6B/6B"
home="$work/home-results"
rm -rf "$home"
mkdir -p "$home"
printf '%s\n' c3.format=utsusemi-check3/1 "stage=51:item6 sleep with volatile memory locked" \
    "c3.exit=HOME: the run stopped here" > "$home/check3_20000101_000000.txt"
printf '%s\n' check3_20000101_000000.txt > "$home/item6_sleep.txt"
RESULTS="$home" ABSENT=results/item6_sleep.txt run_case seed6_home 300 "6" "" \
    "c3.item6.marker=its run ended by itself during the sleep request: removed, (a) asked again" \
    "c3.item6.a1.result=no suspend with volatile memory locked: the lock released, asked again"

# The owner's pages driven by scripted presses: the ready page, every answer key of items 6 and 7, SQUARE's replay of
# a sound, of two sounds, of pictures and of a captured picture, the sleep page's skip (the save lists take the PSP's
# own buttons: skipped in smoke). Every press must reach its page and be taken, no page may wait unscripted, every
# replay must play its sample again (and be heard or seen again), no package read may happen while an answered page is
# still on screen, and the sleep's marker is gone once the request returned. His items run in a whole run's order
# and in the other one: each sets up what it needs itself, so both give the same lines.
gate="CONFIRM YOUR TURN: COME TO THE PSP"
sleep_skip="TRIANGLE YOUR TURN: SLEEP TEST"
ear_eye="SQUARE YOUR TURN: LOOP SEAM (b)
CANCEL YOUR TURN: LOOP SEAM (b)
CONFIRM YOUR TURN: THE MIX (b)
SQUARE YOUR TURN: FADE-IN (c)
LEFT YOUR TURN: FADE-IN (c)
CANCEL YOUR TURN: VOLUME DROP (c)
SQUARE YOUR TURN: SOFT EDGE (d)
CONFIRM YOUR TURN: SOFT EDGE (d)
SQUARE YOUR TURN: WARP CELLS (f)
RIGHT YOUR TURN: WARP CELLS (f)"
owner_pad="$gate
$sleep_skip
$ear_eye"
owner_expect=(c3.pad.used=12 c3.pad.left=0 c3.pad.ignored=0 c3.pad.mismatched=0 c3.pad.unscripted_pages=0
    c3.stale_page_reads=0 "c3.ready=the owner is at the PSP"
    c3.item7.b.loop_seam=1 c3.item7.b.loop_seam.replays=1 c3.item7.b.loop_seam.plays=2
    c3.item7.b.mix=0 c3.item7.b.mix.replays=0 c3.item7.b.mix.plays=1
    c3.item7.c.fade_answer=1 c3.item7.c.fade_answer.replays=1 c3.item7.c.fade_answer.plays=2 c3.item7.c.attack_rose=1
    c3.item7.c.steep=1 c3.item7.c.steep.plays=1
    c3.item7.d.banding=0 c3.item7.d.banding.replays=1 c3.item7.d.banding.plays=2
    "c3.item7.f.diffusion=skipped: the package has no diffused variant of a background (option A's pictures, render.md section 8.1): B has nothing to be compared with"
    c3.item7.d.banding.v1.moved=pass c3.item7.d.banding.v2.moved=pass c3.item7.f.cells.v1.applied=pass
    c3.item7.f.cells=2 c3.item7.f.cells.replays=1 c3.item7.f.cells.plays=2 c3.item7.f.cells_px=16
    c3.item7.branch=changed c3.load.fresh=US_OK
    c3.sense.listened=8 c3.sense.unheard=0 c3.sense.looked=11 c3.sense.unseen=0 c3.sense.moving=4 c3.sense.still=0
    "c3.item6.a=skipped: the owner skipped the sleep: VRAM and volatile memory keep the default 6B"
    c3.item6.volatile_released=1 c3.item6.resume=US_OK "c3.item6.branch=6B/6B")
marker=results/item6_sleep.txt
PAD="$owner_pad" ABSENT="$marker" run_case owner 300 "6 7" "" "${owner_expect[@]}"
PAD="$gate
$ear_eye
$sleep_skip" ABSENT="$marker" run_case owner_7_6 300 "7 6" "" "${owner_expect[@]}"
# Seeded: the loop seam's page takes SQUARE alone (its answer keys lost), and the fade-in's SQUARE plays nothing.
PAD="$owner_pad" EXPECT_FAIL="expected 'c3.pad.ignored=0', got 'c3.pad.ignored=1'" \
    run_case owner_seed_keys 300 "6 7" "c3.item7.b.loop_seam.keys=8" "${owner_expect[@]}"
PAD="$owner_pad" EXPECT_FAIL="expected 'c3.item7.c.fade_answer.plays=2', got 'c3.item7.c.fade_answer.plays=1'" \
    run_case owner_seed_replay 300 "6 7" "c3.item7.c.fade_answer.replay=0" "${owner_expect[@]}"
# Seeded: the soft edge's sample runs before its page (package reads while the volume drop's answered page is still
# shown), and the fade-in's SAS attack is left unrun (silent, its envelope never rises).
PAD="$owner_pad" EXPECT_FAIL="expected 'c3.stale_page_reads=0', got 'c3.stale_page_reads=" \
    run_case owner_seed_stale 300 "6 7" "c3.item7.d.banding.page_first=0" "${owner_expect[@]}"
PAD="$owner_pad" EXPECT_FAIL="expected 'c3.item7.c.attack_rose=1', got 'c3.item7.c.attack_rose=0'" \
    run_case owner_seed_attack 300 "6 7" "c3.item7.c.attack_mixed=0" "${owner_expect[@]}"

if [[ $failures -ne 0 ]]; then
    echo "check3 smoke: $failures runs failed"
    exit 1
fi
echo "check3 smoke: every run ok"
