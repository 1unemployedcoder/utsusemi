#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# The one gate (`make check`) and its fast part (`make quick`); docs/design/agents.md section 3,
# testing.md section 1. Every step must pass. The steps run side by side, each as soon as the steps whose outputs it
# reads have passed (step_needs; every step writes only folders of its own); after a failing step none starts, the
# running ones end, and the gate fails. Builds and test runs use the Mac's cores (-j, parallel tests).
#
#   tools/check.sh [quick|host-tests] [--json]
#
# quick (`make quick`, seconds):
#   format     clang-format --dry-run --Werror over every C file of the tree (engine/, bench/,
#              converter/, tools/ with the lint fixtures; C-FMT-1, X-FMT-1); ruff format --check (P-FMT-1)
#   static     ruff check (P-LINT-1), mypy --strict (P-TYPE-1), shellcheck -S style over tools/*.sh and the
#              engine's test scripts (engine/tests/psp/*.sh and */*.sh, engine/hwtest/*.sh) (S-1)
#   lint       tools/lint.py, every rule of docs/design/style.md (one line per violation)
#   specs      tools/codegen.py --check: T-SPEC (schemas, layouts, the VRAM map, the RAM budget, the
#              derived values) and every generated file current (G-GEN-1)
#   docs       tools/gendocs.py --check: every generated document, block, count and [s:] citation
#              current (T-DOCS), invariant traceability (T-TRACE-INV)
#   host-tests the bench's host tests (pure logic, A/V math, watchdog) and the runtime's host tests
#              (engine/tests, Apple clang with the host flags and sanitizers, built from clean; T-UNIT-C), every
#              program at once and each bounded, named when it runs past its bound (tools/hosttests.py)
#   converter  the converter's tests on synthetic data (T-UNIT-PY, T-CODEC with the generated C, X-FUZZ-1's
#              seeded mutations of every decoder, the command line's JSON and exit codes, INV-CONV-1)
#   tools      the repository tools' tests: result files, T-LINT-FIX (every rule fires on its seeded
#              violation; C fixtures by psp-gcc), T-SPEC fixtures, T-DOCS/T-TRACE-INV fixtures, psp.sh
#   link       last in every mode: no connection reached the link guard's ports (tools/linkguard.py, ruling LR-140),
#              to which every link tool of the gate defaults (UTSUSEMI_LINK_PORT), never to the owner's live PSPLink
# check (`make check`, the gate) = quick, then:
#   converter-ub  X-UB-1: the C extension built a second time, from a copy of the converter's sources, with
#              -fsanitize=undefined -fsanitize-trap=undefined (no runtime library: undefined behaviour
#              traps), and the converter's tests run again on it (the fuzz tests included)
#   eboots     clean build of every bench EBOOT (-Werror), of the link probe, of our copier and of the engine's module
#              smokes (engine/tests/psp/<m>/: ENGINE_SMOKES; app's builds the runtime EBOOT too) with the
#              engine's flag set and pthread-free link (tools/psp.mk); any "warning" in a build log fails;
#              their link maps hold no libpthread/libpthreadglue member (lint.py link, ADR-0089); the
#              measured stack budgets of the toolchain's code the probe and the runtime EBOOT call are
#              current (tools/stack_budgets.py); the Check 3 program (engine/hwtest/: T-HW-BUILD; the smoke
#              step runs its smoke mode) and the slice, frame-counter, whole-game and mock-up EBOOTs
#              (ENGINE_BUILDS) the same way
#   analyze    from clean: every engine source by psp-gcc with the PSP flag set and -fanalyzer; the
#              same without inlining, its call graphs checked by lint.py thr and stack (C-THR-2,
#              C-THR-4, C-VLA-1); clang-tidy (engine/.clang-tidy) on the host compilation database
#              and with the PSP target and headers, one run per source; reuse lint (G-SPDX-1)
#   sfo        PARAM.SFO: MEMSIZE=1 for the memory probe and the Check 3 program, MEMSIZE=2 for the rest
#   media      synthetic test media (lame, x264, ffmpeg); every PSMF parsed back, every movie decoded
#   av-media   the A/V host test program again, with the MP3 index cross-checked against the media
#   headless   PPSSPPHeadless built (tools/build-ppsspp-headless.sh)
#   tool-media VAG codec; the PSMF muxer reproduces the hardware-verified pspautotests PSMF outside the SCR
#   smoke      every EBOOT in PPSSPPHeadless (software renderer) in smoke mode, staged as on the card,
#              with its expected results; the link probe's newlib checks; our copier's job (tools/linkcp/smoke.py:
#              copies, a patch, two failing items, every result read back against the emulated card's files);
#              the engine's module smokes through
#              their one runner (engine/tests/psp/run.sh: every check passes and each expected one is there,
#              no failed assertion): snd's firmware calls on the synthetic media, every pass gpu and fx draw
#              by the GE equal to its CPU model, render's frames of the synthetic package (utsusemi convert
#              --synthetic, written into a temporary folder outside the repository), the runtime EBOOT in test mode
#              (T-SMOKE: every op runs, its op trace equals ir.timeline's, its listed frames equal the CPU model);
#              the frame-counter build's debug channel (engine/tests/psp/perf/smoke.sh: its pad script drives the
#              title into a session, its telemetry and frame dumps written, files only); the whole game's EBOOT
#              on a synthetic session entered with a state and given answers (tools/wholegame.py smoke: the host run
#              equals the timeline, the EBOOT's trace and capture CRCs equal the host run's, again with the skip
#              check's key toggled, its states the auto run's; then a GE pass on it:
#              every render path's first use and each unit's first frame drawn by the GE, no finding);
#              the Check 3 program in smoke mode (engine/hwtest/smoke.sh: its natural run and each seeded verdict
#              path, staged as on the card)
#   ge-parity  T-GE-PARITY: the readback CRCs of the software run equal the PSP's wherever they did
#
# Each step's output goes to build/check/steps/<step>.log and is printed whole when the step ends; with --json stdout
# carries one document instead, {"ok", "steps": [{"name", "ok", "seconds", "violations"}]} (tools/gate_report.py).
# host-tests: the host-tests, converter and tools steps (Makefile `host-tests`), then link.
# However the gate ends (its last step, a failing one, a signal), its exit trap stops every process it started (a walk
# of its descendants: under make or timeout it is no process group's leader) and removes its temporary folder; the
# link guard also watches the gate's shell, which a SIGKILL ends without its trap.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
export PSPDEV="${PSPDEV:-$HOME/pspdev}"
export PATH="$PSPDEV/bin:$PATH"
# no bytecode caches in the tree (and -B below, which -I's isolation does not override): reuse lint
# cannot see git's ignore rule inside a directory git does not track yet, and the gate leaves the
# tree as it found it
export PYTHONDONTWRITEBYTECODE=1
out="$root/build/check"
reference_pmf="$root/.tools/ppsspp/src/pspautotests/tests/video/mpeg/test.pmf"

mode=check
json=0
for arg in "$@"; do
    case "$arg" in
        quick | host-tests) mode="$arg" ;;
        --json) json=1 ;;
        *) echo "usage: tools/check.sh [quick|host-tests] [--json]" >&2; exit 2 ;;
    esac
done

note() { printf '%s\n' "$*" >&2; }
# every Python tool runs on the converter's uv interpreter (the Python of converter/.python-version)
py() { uv run --locked --project "$root/converter" python -I -B "$@"; }
uvx_() { uv run --locked --project "$root/converter" "$@"; }
command -v uv >/dev/null || { note "check: uv not found"; exit 2; }
# every build runs on GNU make 4 or later (ruling LR-79: Apple's make 3.81 keeps whole-second mtimes, so a source edited
# within the second of its object's build is not rebuilt): Homebrew's gmake (tools/versions.toml [brew] make)
gnumake=""
for m in gmake make; do
    if [[ "$("$m" --version 2>/dev/null | head -n 1)" =~ ^GNU\ Make\ ([0-9]+)\. ]] && ((BASH_REMATCH[1] >= 4)); then
        gnumake="$m"
        break
    fi
done
[[ -n "$gnumake" ]] || { note "check: GNU make 4 or later not found (ruling LR-79): tools/setup.sh --install"; exit 2; }
# the Mac's cores: every make runs that many jobs and the tests run as many (no --output-sync: pspdev's ld spins when
# make's output sync holds its stdout, measured on the bench's links)
cores="$(sysctl -n hw.ncpu 2>/dev/null || getconf _NPROCESSORS_ONLN)"
mk() { "$gnumake" -j"$cores" "$@"; }
mk1() { "$gnumake" "$@"; }  # one job: the smoke step's runs, in their order (the eboots step built their EBOOTs)
# the checkers' own --json documents, which tools/gate_report.py reads from the step logs
checker() { if [[ $json -eq 1 ]]; then py "$@" --json; else py "$@"; fi; }

# ---- quick ------------------------------------------------------------------------------------------

step_format() {
    local c_files=()
    # the working tree's files: a file deleted but not yet committed is still in git's index
    while IFS= read -r f; do [[ -f "$f" ]] && c_files+=("$f"); done < <(git ls-files --cached --others \
        --exclude-standard '*.c' '*.h')
    uvx_ clang-format --dry-run --Werror "${c_files[@]}"
    (cd converter && uv run --locked ruff format --check .. --quiet)
}

step_static() {
    (cd converter && uv run --locked ruff check ../tools src tests --quiet && uv run --locked mypy)
    uvx_ shellcheck -S style tools/*.sh tools/linkprobe/*.sh engine/tests/psp/*.sh engine/tests/psp/*/*.sh \
        engine/hwtest/*.sh
}

step_lint() { checker tools/lint.py; }
step_specs() { checker tools/codegen.py --check; }
step_docs() { checker tools/gendocs.py --check; }

# the bench's A/V host test program (A/V math, watchdog) into the folder $1
av_tests() {
    clang -std=c11 -O2 -Wall -Wextra -Werror -o "$1/av_tests" \
        bench/tests/av_tests.c bench/src/avmath.c bench/src/pixmath.c bench/src/wdlogic.c -lm
}

step_host_tests() {
    local d="$out/host" t tests=()
    rm -rf "$d" "$out/engine"  # from clean, like the EBOOTs: no object of an earlier run stands in for a changed source
    mkdir -p "$d"
    clang -std=c11 -O2 -Wall -Wextra -Werror -o "$d/host_tests" \
        bench/tests/host_tests.c bench/src/pixmath.c bench/src/fmt.c bench/src/stats.c -lm
    av_tests "$d"
    mk -s -f tools/engine-check.mk OUT="$out/engine" host
    for t in "$out"/engine/host/test_*; do if [[ -f "$t" && -x "$t" ]]; then tests+=("$t"); fi; done
    py tools/hosttests.py --jobs "$cores" "$d/host_tests" "$d/av_tests" "${tests[@]}"
}

# A pytest command in SHARDS runs side by side (tools/shard.py: each run takes the next test file no run has taken, so
# the runs together run every test once, each file whole in one run); the step fails when any run fails. Their outputs
# print one after another.
shards=$((cores < 8 ? cores : 8))
sharded() {
    local i failed=0 d
    d="$(mktemp -d "$gate_tmp/pytest.XXXXXX")"
    mkdir "$d/claims"
    for ((i = 0; i < shards; i++)); do
        { set +e; "$@" -p no:cacheprovider --shard="$d/claims" > "$d/$i.log" 2>&1; echo $? > "$d/$i.status"; } &
    done
    wait
    for ((i = 0; i < shards; i++)); do
        cat "$d/$i.log"
        if [[ "$(cat "$d/$i.status")" != 0 ]]; then note "pytest --shard $i/$shards failed"; failed=1; fi
    done
    return "$failed"
}

step_converter() { (cd converter && sharded uv run --locked pytest); }

step_converter_ub() {
    local d="$out/ub"
    rm -rf "$d"
    mkdir -p "$d/project"
    # a copy of the build inputs, so that setuptools' build folder (and its object cache) is the copy's
    cp converter/setup.py converter/pyproject.toml converter/README.md "$d/project/"
    rsync -a --exclude '__pycache__' --exclude '*.so' --exclude '*.egg-info' converter/src/ "$d/project/src/"
    CFLAGS="-fsanitize=undefined -fsanitize-trap=undefined" \
        uv build --offline --quiet --wheel --out-dir "$d/dist" "$d/project"
    unzip -q "$d"/dist/*.whl 'utsusemi/*/_native*.so' -d "$d/site"
    # the tests import the repository's sources and these extensions, bgi's and psp's (converter/tests/conftest.py
    # checks both)
    (cd converter && UTSUSEMI_UB_DIR="$d/site/utsusemi/bgi" sharded uv run --locked pytest)
}
step_tools() { sharded py -m pytest -q "$root/tools/tests"; }

# the owner's live PSPLink (ruling LR-140): the gate's link tools default to the guard's ports (UTSUSEMI_LINK_PORT,
# set below), which record every connection; one is a test that probed the default port instead of its stub's
step_link() { py tools/linkguard.py check "$out/link.record"; }

# ---- the rest of the gate ---------------------------------------------------------------------------

# the engine's module smokes in folders of their own (engine/tests/psp/<m>/: its Makefile builds <m>smoke and
# runs it through engine/tests/psp/run.sh with its expectations)
ENGINE_SMOKES=(snd gpu fx render text ui video app)
# the engine's EBOOTs the gate builds (engine/tests/psp/<m>/, <m>.map): the slice's driver (it plays the owner's package),
# the frame-counter build (the owner's card), the whole game's sessions (tools/wholegame.py ppsspp, gepass) and the
# interface mock-ups' (tools/uimock.py: the owner's copies) and PSPLink's `ld` in the emulator (the frame-counter
# build's smoke runs a link run's end through it: ruling LR-257); the frame-counter and whole-game builds run in the
# smoke step on synthetic packages
ENGINE_BUILDS=(slice perf whole uimock linkld)

# variant card-folder MEMSIZE smoke-timeout
EBOOTS=(
    "check2 subahibi_check2 2 300"
    "full subahibi_bench 2 600"
    "mem1 subahibi_mem1 1 120"
    "audio subahibi_audio 2 300"
    "vpsmf subahibi_vpsmf 2 300"
    "vnal subahibi_vnal 2 120"
    "sys subahibi_sys 2 120"
)

# A build of the eboots step: `add_build NAME [MAKE ARGS...]` writes its rule into the step's makefile ($mf, of
# step_eboots), its log build-NAME.log and its status build-NAME.status in $out/eb.
add_build() {
    local name="$1" a args=""
    shift
    for a in "$@"; do args="$args '$a'"; done
    names+=("$name")
    # shellcheck disable=SC2016 # make's variables and the recipe's own $? are make's to expand
    printf '%s:\n\t@$(MAKE) %s > %s 2>&1; echo $$? > %s\n' "$name" "$args" "'$out/eb/build-$name.log'" \
        "'$out/eb/build-$name.status'" >> "$mf"
}

# a build of the eboots step, ended: it succeeded, its log is warning-free and (EBOOT given) the EBOOT is there
built() {
    local name="$1" eboot="${2:-}" log="$out/eb/build-$1.log"
    if [[ "$(cat "$out/eb/build-$name.status")" != 0 ]]; then
        tail -n 40 "$log"; note "build ($name) failed, see $log"; return 1
    fi
    if /usr/bin/grep -in 'warning' "$log"; then note "build ($name) is not warning-free, see $log"; return 1; fi
    if [[ -n "$eboot" ]]; then
        [[ -s "$eboot" ]] || { note "$eboot missing"; return 1; }
        echo "built $name ($(wc -c < "$eboot" | tr -d ' ') bytes), warning-free"
    fi
}

step_eboots() {
    local e variant m mf="$out/eb/builds.mk" names=() maps=()
    rm -rf "$out/eb"
    mkdir -p "$out/eb"
    # every build into its own folder, all under one make: they share its jobs (the cores)
    for e in "${EBOOTS[@]}"; do
        read -r variant _ _ _ <<< "$e"
        add_build "$variant" -C bench VARIANT="$variant" OUT="$out/eb/$variant"
    done
    add_build linkprobe -C tools/linkprobe OUT="$out/eb/linkprobe"
    add_build linkcp -C tools/linkcp OUT="$out/eb/linkcp"  # our copier, which a deploy over PSPLink loads (tools/pspkit/linkcp.py)
    for m in "${ENGINE_SMOKES[@]}"; do add_build "${m}smoke" -C "engine/tests/psp/$m" OUT="$out/eb/${m}smoke"; done
    for m in "${ENGINE_BUILDS[@]}"; do add_build "$m" -C "engine/tests/psp/$m" OUT="$out/eb/$m"; done
    # T-HW-BUILD: the Check 3 program (testing.md; the owner runs it on the PSP, the smoke step in PPSSPP)
    add_build check3 -C engine/hwtest OUT="$out/eb/check3"
    mk -f "$mf" "${names[@]}"
    for e in "${EBOOTS[@]}"; do
        read -r variant _ _ _ <<< "$e"
        built "$variant" "$out/eb/$variant/EBOOT.PBP"
    done
    built linkprobe
    built linkcp
    maps+=(--map "$out/eb/linkprobe/linkprobe.map" --map "$out/eb/linkcp/linkcp.map")
    for m in "${ENGINE_SMOKES[@]}"; do
        built "${m}smoke"
        maps+=(--map "$out/eb/${m}smoke/${m}smoke.map")
    done
    for m in "${ENGINE_BUILDS[@]}"; do
        built "$m" "$out/eb/$m/EBOOT.PBP"
        maps+=(--map "$out/eb/$m/$m.map")
    done
    built check3 "$out/eb/check3/EBOOT.PBP"
    maps+=(--map "$out/eb/check3/check3.map")
    checker tools/lint.py link "${maps[@]}"
    checker tools/stack_budgets.py --check --build "$out/eb/linkprobe" --build "$out/eb/appsmoke/runtime"
}

step_analyze() {
    # a folder of its own (the host-tests step builds and clears $out/engine beside it)
    local o="$out/analyze" tidy="uv run --locked --project $root/converter clang-tidy"
    rm -rf "$o"
    mk -s -f tools/engine-check.mk OUT="$o" psp graph "$o/host/compile_commands.json"
    checker tools/lint.py thr stack --build "$o/graph"
    # every source's run (-k): the findings of all of them, as one clang-tidy over all the sources printed them
    mk -k -s -f tools/engine-check.mk OUT="$o" tidy tidy-psp CLANG_TIDY="$tidy"
    py tools/reuse_lint.py --quiet  # reuse lint with the whole-character prefix fix (tools/reuse_lint.py)
}

step_sfo() {
    local e variant memsize
    for e in "${EBOOTS[@]}"; do
        read -r variant _ memsize _ <<< "$e"
        py tools/sfo.py "$out/eb/$variant/PARAM.SFO" MEMSIZE="$memsize"
    done
    py tools/sfo.py "$out/eb/check3/PARAM.SFO" MEMSIZE=1  # the engine's setting (system.md section 5)
}

step_media() { py tools/gen_media.py "$out/media"; }

step_av_media() {
    local d="$out/av"
    rm -rf "$d"
    mkdir -p "$d"
    av_tests "$d"
    py tools/hosttests.py "$d/av_tests" -- "$out/media"
}

step_headless() { tools/build-ppsspp-headless.sh; }

step_tool_media() {
    [[ -s "$reference_pmf" ]] || { note "$reference_pmf missing (PPSSPP checkout without pspautotests?)"; return 1; }
    py tools/test_tools.py "$reference_pmf"
}

expect_audio=(
    audio.limits.mp3lib.two_handles=pass
    audio.codec.three_concurrent=pass
    audio.codec.four_concurrent=1
    audio.raw.delay_matches_tag=pass
    audio.raw.seek_aligned=pass
    audio.raw.seam_clean=pass
    audio.sas.loop_seamless=pass
    audio.mix.s.222.crossfade=pass
    audio.mix.r.222.crossfade=pass
    audio.mix.s.333.crossfade=pass
    audio.mix.r.333.crossfade=pass
    audio.mix.s.222.voice_end_flag=pass
    audio.mix.r.222.voice_end_flag=pass
    "audio.listen.rawloop=skipped: smoke mode (PPSSPPHeadless has no listener)"
)
expect_vpsmf=(
    video.a.probe.pictures_ok=3
    video.a30.accepted=pass
    video.a25.accepted=pass
    video.a30.av_sync=pass
    video.a25.av_sync=pass
    "video.a.owner_check=skipped: smoke mode (no viewer)"
)
# PPSSPP has no flash0:/kd/mpeg_vsh.prx and leaves sceMpegGetAvcNalAu unimplemented
# (provenance.md PF-4): path B can only be measured on the PSP. The skip is recorded.
expect_vnal=(
    "video.b.status=skipped: modules did not load (rc 0x80010002) - PPSSPP has no flash0:/kd/mpeg_vsh.prx"
)
expect_sys=(
    sys.save.auto_roundtrip=pass
    sys.save.files_ok=pass
    sys.sleep.stream_ok=pass
    "sys.save.dialog=skipped: smoke mode (dialogs need the owner)"
    "sys.sleep.status=skipped: smoke mode (PPSSPPHeadless cannot suspend); streamed and played 2 s"
)
# check2: the owner-proof title. Its interactive steps (two dialogs, the sleep) skip with the
# reason recorded; everything the emulator can honestly check must pass; no viewing question.
expect_check2=(
    audio.codec.three_concurrent=pass
    audio.codec.four_concurrent=1
    sys.save.auto_roundtrip=pass
    sys.save.files_ok=pass
    "sys.save.dialog=skipped: smoke mode (dialogs need the owner)"
    sys.sleep.stream_ok=pass
    "sys.sleep.status=skipped: smoke mode (PPSSPPHeadless cannot suspend); streamed and played 2 s"
    video.a.probe.pictures_ok=3
    video.a30.accepted=pass
    video.a25.accepted=pass
    video.a30.av_sync=pass
    video.a25.av_sync=pass
)

step_smoke() {
    local e variant dir timeout_s expects
    for e in "${EBOOTS[@]}"; do
        read -r variant dir _ timeout_s <<< "$e"
        tools/stage.sh "$out/eb/$variant/EBOOT.PBP" "$dir" "$out/media" "$out/stage"
        expects=()
        case "$variant" in
            check2) expects=("${expect_check2[@]}") ;;
            audio) expects=("${expect_audio[@]}") ;;
            vpsmf) expects=("${expect_vpsmf[@]}") ;;
            vnal) expects=("${expect_vnal[@]}") ;;
            sys) expects=("${expect_sys[@]}") ;;
        esac
        tools/smoke.sh "$out/stage/$dir" "$dir" "$out/smoke-$variant" "$timeout_s" ${expects[@]+"${expects[@]}"}
    done
    tools/linkprobe/run.sh "$out/eb/linkprobe/EBOOT.PBP" "$out/smoke-linkprobe" 60
    py tools/linkcp/smoke.py "$out/eb/linkcp/EBOOT.PBP" "$out/smoke-linkcp" 120
    # render's and text's synthetic package, never in the tree: the gate's temporary folder, which its exit removes
    local pkg="$gate_tmp/smoke-package"
    mkdir -p "$pkg"
    for e in "${ENGINE_SMOKES[@]}"; do
        mk1 -s -C "engine/tests/psp/$e" OUT="$out/eb/${e}smoke" MEDIA="$out/media" PKG="$pkg" smoke
    done
    mk1 -s -C engine/tests/psp/perf OUT="$out/eb/perf" PKG="$pkg" smoke  # the frame-counter build's debug channel
    mk1 -s -C engine/tests/psp/whole OUT="$out/eb/whole" PKG="$pkg" smoke  # a planned session: the EBOOT against the host
    mk1 -s -C engine/hwtest OUT="$out/eb/check3" MEDIA="$out/media" smoke  # the eboots step's build
}

step_ge_parity() {
    local psp_bench=(bench/results/2026-11-28/bench_*.txt)
    local emu_bench=("$out"/smoke-full/home/.ppsspp/PSP/GAME/subahibi_bench/results/*.txt)
    checker tools/ge_parity.py "${psp_bench[0]}" "${emu_bench[0]}"
}

# ---- the runner -------------------------------------------------------------------------------------

do_step() {
    case "$1" in
        format) step_format ;;
        static) step_static ;;
        lint) step_lint ;;
        specs) step_specs ;;
        docs) step_docs ;;
        host-tests) step_host_tests ;;
        converter) step_converter ;;
        converter-ub) step_converter_ub ;;
        tools) step_tools ;;
        eboots) step_eboots ;;
        analyze) step_analyze ;;
        sfo) step_sfo ;;
        media) step_media ;;
        av-media) step_av_media ;;
        headless) step_headless ;;
        tool-media) step_tool_media ;;
        smoke) step_smoke ;;
        ge-parity) step_ge_parity ;;
        link) step_link ;;
        *) note "check: no step $1"; return 2 ;;
    esac
}

# the steps whose outputs a step reads; it starts once they have passed (one not in the mode: nothing to wait for)
step_needs() {
    case "$1" in
        sfo) echo eboots ;;
        av-media) echo media ;;
        tool-media) echo headless ;;  # the reference PSMF of the PPSSPP checkout
        smoke) echo eboots media headless ;;
        ge-parity) echo smoke ;;
        link) echo "${steps[@]}" ;;  # last: the connections of every step
    esac
}

now() { if [[ -n "${EPOCHREALTIME:-}" ]]; then echo "${EPOCHREALTIME/,/.}"; else date +%s; fi; }

# A step runs in a background subshell with errexit on, its output into its log; it writes its status and seconds
# into <log>.status as it ends. Its subshell is a plain command there, never in an `if`, `!`, `&&` or `||` context,
# where bash ignores errexit in every function and subshell below and a step would pass on its last command alone.
start_step() {
    local name="$1" log="$out/steps/$1.log"
    {
        set +e
        local start status
        start="$(now)"
        (set -e; do_step "$name") > "$log" 2>&1 < /dev/null
        status=$?
        printf '%s %s\n' "$status" "$(awk -v a="$start" -v b="$(now)" 'BEGIN { printf "%.1f", b - a }')" > "$log.st"
        mv "$log.st" "$log.status"
    } &
}

# the state of the mode's step $1 (waiting, running, passed, failed); a step not in the mode: passed
step_state() {
    local j
    for ((j = 0; j < ${#steps[@]}; j++)); do
        if [[ ${steps[j]} == "$1" ]]; then echo "${state[j]}"; return 0; fi
    done
    echo passed
}

# Every step of the mode, each started as soon as its needs have passed; when one fails no step starts, the running
# ones end and the gate fails. A step's output is printed whole when it ends (not with --json, which reads the logs),
# its line written to steps.tsv then.
step_failed=0
state=()
run_steps() {
    local n=${#steps[@]} i d ready running=0 status seconds log
    for ((i = 0; i < n; i++)); do state[i]=waiting; done
    while :; do
        for ((i = 0; i < n; i++)); do
            log="$out/steps/${steps[i]}.log"
            [[ ${state[i]} == running && -s "$log.status" ]] || continue
            read -r status seconds < "$log.status"
            running=$((running - 1))
            printf '%s\t%s\t%s\t%s\n' "${steps[i]}" "$status" "$seconds" "$log" >> "$out/steps.tsv"
            if [[ $json -eq 0 ]]; then note "== ${steps[i]}"; cat "$log"; fi
            if [[ $status -eq 0 ]]; then
                state[i]=passed
                note "   ok (${steps[i]}, ${seconds} s)"
            else
                state[i]=failed
                step_failed=1
                note "check: FAIL: ${steps[i]} (${seconds} s)"
            fi
        done
        for ((i = 0; i < n && step_failed == 0; i++)); do
            [[ ${state[i]} == waiting ]] || continue
            ready=1
            for d in $(step_needs "${steps[i]}"); do
                if [[ $d != "${steps[i]}" && "$(step_state "$d")" != passed ]]; then ready=0; fi
            done
            [[ $ready -eq 1 ]] || continue
            state[i]=running
            running=$((running + 1))
            note ".. ${steps[i]}"
            start_step "${steps[i]}"
        done
        [[ $running -gt 0 ]] || break
        sleep 0.1
    done
    for ((i = 0; i < n; i++)); do  # every step ran, unless one failed
        if [[ ${state[i]} == waiting && $step_failed -eq 0 ]]; then note "check: ${steps[i]} never ready"; step_failed=1; fi
    done
}

finish() {
    local status=$1
    if [[ $json -eq 1 ]]; then
        py tools/gate_report.py "$out/steps.tsv" || true
    elif [[ $status -eq 0 ]]; then
        echo; echo "check: all green ($mode)"
    fi
    exit "$status"
}

# this shell's descendants now, one pid a line into $gate_tmp/pids (the ps that lists them aside): the processes the
# gate started, whatever process group they are in
# shellcheck disable=SC2329 # the exit trap's (stop_gate)
gate_pids() {
    ps -A -o pid= -o ppid= -o comm= > "$gate_tmp/ps"
    awk -v top="$$" '
        { parent[$1] = $2; name[$1] = $3 }
        END {
            want[top] = 1
            for (grew = 1; grew;) {
                grew = 0
                for (p in parent) if (!(p in want) && (parent[p] in want)) { want[p] = 1; grew = 1 }
            }
            for (p in want) if (p != top && !(parent[p] == top && name[p] ~ /(^|\/)ps$/)) print p
        }' "$gate_tmp/ps" > "$gate_tmp/pids"
}

# The exit trap: every process the gate started stops, then its temporary folder goes. Each listed process is stopped
# first (a stopped process starts no other), the listing repeated until it finds no new one; then all get SIGTERM and
# go on, and what still runs after two seconds gets SIGKILL.
# shellcheck disable=SC2329 # the exit trap
stop_gate() {
    local p seen=" " grew=1 pids=() left=() t
    while [[ $grew -eq 1 ]]; do
        grew=0
        gate_pids
        while read -r p; do
            if [[ $seen != *" $p "* ]]; then seen="$seen$p "; pids+=("$p"); kill -STOP "$p" 2> /dev/null || :; grew=1; fi
        done < "$gate_tmp/pids"
    done
    if [[ ${#pids[@]} -gt 0 ]]; then
        kill -TERM "${pids[@]}" 2> /dev/null || :
        kill -CONT "${pids[@]}" 2> /dev/null || :
        for t in $(seq 1 20); do
            left=()
            while read -r p; do left+=("$p"); done < <(ps -o pid= -o stat= -p "$(IFS=,; echo "${pids[*]}")" 2> /dev/null |
                awk '$2 !~ /^Z/ { print $1 }')
            [[ ${#left[@]} -gt 0 ]] || break
            if [[ $t -eq 20 ]]; then kill -KILL "${left[@]}" 2> /dev/null || :; fi
            sleep 0.1
        done
    fi
    rm -rf "$gate_tmp"
}

mkdir -p "$out/steps"
: > "$out/steps.tsv"
rm -f "$out"/steps/*.status
gate_tmp="$(mktemp -d "${TMPDIR:-/tmp}/utsusemi-gate.XXXXXX")"  # the gate's temporary files, never in the tree
trap 'stop_gate' EXIT
# the link guard (tools/linkguard.py, ruling LR-140): every link tool of the gate defaults to its ports, never to the
# owner's live link (usbhostfs_pc's 10000 or his base); the link step, last, fails on any connection it recorded. exec:
# the guard is this shell's child (no shell between), and it watches this shell (a SIGKILL runs no exit trap)
rm -f "$out/link.port"
(exec uv run --locked --project "$root/converter" python -I -B tools/linkguard.py serve "$out/link.port" \
    "$out/link.record" "$$") &
for _ in $(seq 1 200); do [[ -s "$out/link.port" ]] && break; sleep 0.05; done
[[ -s "$out/link.port" ]] || { note "check: the link guard did not start (tools/linkguard.py)"; exit 2; }
UTSUSEMI_LINK_PORT="$(cat "$out/link.port")"
export UTSUSEMI_LINK_PORT
quick_steps=(format static lint specs docs host-tests converter tools)
case "$mode" in
    host-tests) steps=(host-tests converter tools link) ;;
    quick) steps=("${quick_steps[@]}" link) ;;
    check) steps=("${quick_steps[@]}" converter-ub eboots analyze sfo media av-media headless tool-media smoke ge-parity link) ;;
esac
run_steps
[[ $step_failed -eq 0 ]] || finish 1
finish 0
