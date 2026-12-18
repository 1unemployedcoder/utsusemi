#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# `make data-check GAME_JP=<dir> GAME_EN=<dir> KOHD=<dir> [DATA_OUT=<dir>] [ORACLE_FROM=<dir>]`: the converter on the
# owner's real copies (optional; never part of `make check`, which needs no game data). The HD mode needs all three
# copies: a partial run checks less than the design cites and is a usage error; GAME_EN alone is the Steam mode (below).
#
# For each copy: `utsusemi inventory` (every entry of every archive decoded, Vorbis decoded
# to PCM, movies decoded frame by frame) and `utsusemi census` (dispatch table, every scenario
# file decompiled by OpenBGI and verified, argument counts cross-checked, system programs round
# tripped). Fails on any undecoded entry, decompile failure or argument-count disagreement. For the
# JP copy it also checks the command table (coverage.md / commands.md current renderings of their
# JSON, every census command judged: `utsusemi commands --check`). The census folder's coverage.json and
# evidence.json are made only from the reference traces (`utsusemi coverage`, `utsusemi evidence`), which this script
# does not run: a DATA_OUT without them (a fresh one) takes them from ORACLE_FROM, an earlier DATA_OUT of the same game
# copy and census - taken only when its census.json is this run's but for the copy's folder (the SHA-256 of the system
# programs and of every scenario file, the dispatch table, the OpenBGI build, every command's counts) and its tables
# carry that census's commands row for row; copied with their SHA-256 in the log (a DATA_OUT holding other tables is
# refused, never overwritten), the command table rendered from them and this tree's judgements, then checked
# (`tools/package.py oracle`, rulings LR-310 and LR-326). A DATA_OUT without them and no ORACLE_FROM, or an ORACLE_FROM
# that names DATA_OUT or holds no tables, is refused (exit 3) before any work; a census that is not ORACLE_FROM's fails
# the step. The same goes for the reference traces themselves (jp/trace*, measured once by the reference player), which
# the timeline below reads (the auto traces' delay per byte and T-TRACE, the skip traces' pacing and skip check): a
# DATA_OUT without trace folders takes ORACLE_FROM's, cloned, each folder named with its SHA-256 in the log; a run that
# would hold no auto or no skip trace (neither DATA_OUT nor ORACLE_FROM holding them, or DATA_OUT's own lacking a pace:
# never mixed with ORACLE_FROM's) is refused (exit 3) before any work (ruling LR-380); INPUTS_ONLY=1 takes them where
# ORACLE_FROM holds them and goes on without them where it does not (the fast package converts without them, LR-378).
#
# Each copy is checked for what the port takes from it. JP: everything (pictures, sound, movies,
# scenarios). EN: the port takes its text (and later pictures), never its sound, which comes from
# JP - so its BW sounds are identified but not decoded, listed as "not consumed: audio comes
# from JP" (inventory --skip-audio).
#
# With both copies and the fan translation of the extra chapter (KOHD, the patch folder), the EN <-> JP
# alignment is computed again and must equal the game profile's tables in the repository, which must
# be content-free (utsusemi align --check: schemas, and no string of the profile found in the game's
# texts); the same step compares each copy's decode digest, which its inventory above computed with the
# current decoder, with the profile's decode.json and names the copy and both values when they differ
# (INV-CONV-5, utsusemi.bgi.decode_digest); then the channels of every sound of the JP copy are measured (utsusemi channels:
# pass 7 stores a sound mono where they are equal; DATA_OUT/channels), and the JP copy's scenario files are lowered into IR units
# (utsusemi lower: every file with no error, every op it produces at least its use_min, every track within
# limits.keyframes; the counts in DATA_OUT/ir/lower.json), then texts and pages (--align: passes 2 and 3 with the
# pinned fonts of tools/setup.sh --install; every page within its text area, INV-CONV-3; the text counts equal to
# the alignment summary's; DATA_OUT/ir/text.json, layout.json, layout-review.md) and the timeline (--traces: pass 4;
# the whole-game replay reaches every source op and settles every site that waited for it, one window style per unit
# entry and message; every unit on the clock; the skip traces' pacing; every placement the planning runs show of a
# picture whose chosen source has other dimensions fits, or pictures.json lists it for review (misfits to
# DATA_OUT/ir/placements.json, recorded by `utsusemi align --placements`); DATA_OUT/ir/timeline.json) with pass 5 run on
# the replay's paths before the clock (the shots and their cameras: the profile's hints.json must cover exactly the
# pictures the IR shows, DATA_OUT/ir/shown.json, and once framing.json exists every shot needs the owner's camera; the
# CAMERA ops in the batches; DATA_OUT/ir/shots.json, the framing facts in timeline.json), pass 6 on the units with their
# cameras (every draw of every picture on the replay's paths, the stored scales and variant chains, INV-GPU-6 over every
# draw; DATA_OUT/ir/scale.json, the facts in timeline.json) and pass 7 (the routes of every sound played, mono where the
# channel measurements find the channels equal; the mixer on the planning run and on a skip-mode run of
# every unit: streams with the degrade rule, SAS voices, the clip allocator, the loop pool; DATA_OUT/ir/route.json, the
# facts in timeline.json), pass 8 (the masked sprites, the cross-fade pairs and their tables, the diffusion variants and
# the hard-light set-ups; DATA_OUT/ir/masks.json, xfade.json, prerender.json), pass 9 (the working set on every path and
# the preload plan on the minimum-reading sessions: INV-MEM-3 and INV-IO-1 at every item, with pass 6's crop-chain
# feedback round; DATA_OUT/ir/preload.json) and pass 10 (every frame of every path priced from the cost model after
# opaque-cell culling with render.md section 6's remedies, INV-TIME-3, the lights' and the rain's live bounds against the
# runtime's caps; the 20 most expensive frames and Check 3 item 3's five in DATA_OUT/ir/cost.json). Then the face hints are
# detected again on the shown pictures and compared with the profile's hints.json (`utsusemi align --check --shown`: two
# runs equal; the counts per picture class in DATA_OUT/align/hints.json). Then T-REPRO (testing.md, INV-CONV-1): the
# copies converted three times (`utsusemi convert`) - under two hash seeds, each with a clean cache, and under a third
# seed through the first run's cache - and every file the three write byte-identical: the packs, the manifest, the
# budget and the IR documents, whose verdicts reach no pack (cost.json's measured times, preload.json) (DATA_OUT/repro/a
# holds the package and its budget, budget.json: pass 10's budget part, the card, RAM and pool tables of the package as
# written, a broken budget failing the conversion; the other runs and the second cache are removed once equal). Then
# G-DATA-2 (ruling LR-77, the owner's decision of 2026-12-12): every file and asset name of the two inventories, of the
# KoHD folder and of the JP and EN copies' archives searched in every file of the repository (`tools/gamenames.py scan`:
# a finding names the file by its hash only; no path is exempt), every evidence citation of a census program within
# its census file, and every such name failing the gate's own search (`tools/gamenames.py names --check`: the game
# profile's names.json, which `names --write` regenerates, holds what the gate needs). Last, `lint.py cite coverage --data DATA_OUT` checks the design's [s1:] citations (the
# budget's among them) and the coverage map against these outputs, `gendocs.py --data` writes the coverage map with the
# census's call counts (DATA_OUT/docs/bgi-coverage-counts.md), and `codegen.py --check --data` the specs' derived values
# whose inputs are these outputs (the pack index's capacity against the package's asset count among them).
#
# Outputs go to DATA_OUT/<jp|en>/{inventory,census}, DATA_OUT/align, DATA_OUT/channels, DATA_OUT/docs, DATA_OUT/repro
# (DATA_OUT/budget, the replaced Stage 1 projection's folder, is removed: no stale output stays a source of facts);
# DATA_OUT must lie outside the repository (the converter and gendocs refuse otherwise).
#
# The fast path (brief 425, lane LOOP): once the input steps (the inventories and censuses, the command table, the
# alignment, the channels) pass, DATA_OUT/inputs.json records per input step the digest of what makes its output
# (`tools/package.py inputs --write`), which tools/package.sh checks before it takes these outputs for its one
# conversion; INPUTS_ONLY=1 stops there (the inputs and their stamp, no lowering, no T-REPRO, no names or citations:
# not an acceptance check). A fresh DATA_OUT for the fast path: INPUTS_ONLY=1 ORACLE_FROM=<an earlier DATA_OUT>.
set -euo pipefail
# no bytecode caches in the tree, as in tools/check.sh: the gate's reuse lint reads every file git does not
# ignore, and caches inside a package directory not yet in git are not reported as ignored
export PYTHONDONTWRITEBYTECODE=1

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GAME_JP="${GAME_JP:-}"
GAME_EN="${GAME_EN:-}"
KOHD="${KOHD:-}"
DATA_OUT="${DATA_OUT:-$HOME/Projects/life/psp3000-data/out}"
INPUTS_ONLY="${INPUTS_ONLY:-0}"
# an earlier DATA_OUT of the same game copy and census whose oracle tables a DATA_OUT without them takes (no default:
# the tables are named, never found)
ORACLE_FROM="${ORACLE_FROM:-}"
# the PSP runs' GE times by site (tools/sitetimes.py, ruling LR-198): where a run measured a site within the budget,
# pass 10 takes no remedy there; MEASURED names the file (outside the repository), else the default if it exists
MEASURED="${MEASURED:-$HOME/Projects/life/psp3000-data/measured.json}"
measured=()
if [[ -f "$MEASURED" ]]; then
    measured=(--measured "$MEASURED")
fi

log() { printf '[data-check] %s\n' "$*"; }
# The Steam mode (ruling LR-336; utsusemi.bgi.copyset): GAME_EN alone, the EN Steam copy (with JAST's full-content
# patch: the profile knows that copy), no JP copy, no KoHD. Its inputs: the copy told by its hashes before any work
# (tools/steamprofile.py identify: its scenario files the profile's EN copy's), its inventory with every sound decoded
# (the port's sound is the EN copy's; its failures must be the copy's own broken voices, steam.BROKEN_VOICES, and its
# pictures the profile's EN digest), its census, its sounds' channels, and the stamp the fast package checks
# (tools/package.py inputs). INPUTS_ONLY=1 stops there; else one conversion in the Steam mode (`utsusemi convert` with
# the EN copy alone, into DATA_OUT/steam: its checks must find nothing). The HD mode's checks that need the JP copy (the
# command table, the alignment, the reference traces, T-REPRO, the names, the citations) are the HD data-check's.
if [[ -n "$GAME_EN" && -z "$GAME_JP" && -z "$KOHD" ]]; then
    [[ -d "$GAME_EN" ]] || { echo "data-check: $GAME_EN is not a directory" >&2; exit 2; }
    cd "$ROOT/converter"
    uv sync --locked --quiet
    py() { uv run --locked python -I -B "$@"; }
    log "steam: the copy told by its scenario files"
    py "$ROOT/tools/steamprofile.py" identify --game "$GAME_EN" || { log "steam: not the EN copy the profile knows"; exit 3; }
    "$ROOT/tools/build-openbgi.sh"
    status=0
    log "steam: inventory of $GAME_EN (every sound decoded)"
    uv run --locked utsusemi inventory --game "$GAME_EN" --out "$DATA_OUT/en/inventory" || true  # its verdict: next
    if ! py "$ROOT/tools/steamprofile.py" identify --game "$GAME_EN" --inventory "$DATA_OUT/en/inventory"; then
        log "steam: inventory FAILED (its failures are not the copy's own broken voices, or its pictures not the EN copy's)"
        status=1
    fi
    log "steam: census of $GAME_EN"
    if ! uv run --locked utsusemi census --game "$GAME_EN" --out "$DATA_OUT/en/census"; then
        log "steam: census FAILED (see $DATA_OUT/en/census/census.md)"
        status=1
    fi
    log "steam: channels: every sound of the EN copy measured"
    if ! uv run --locked utsusemi channels --inventory "$DATA_OUT/en/inventory/inventory.json" --game "$GAME_EN" \
            --out "$DATA_OUT/channels"; then
        log "steam: channels FAILED"
        status=1
    fi
    rm -f "$DATA_OUT/inputs.json"
    if [[ $status -eq 0 ]] && ! py "$ROOT/tools/package.py" inputs --data "$DATA_OUT" --write; then
        log "steam: inputs stamp FAILED"
        status=1
    fi
    if [[ "$INPUTS_ONLY" == "1" || $status -ne 0 ]]; then
        if [[ $status -eq 0 ]]; then log "steam: inputs green -> $DATA_OUT (INPUTS_ONLY)"; else log "FAILED"; fi
        exit $status
    fi
    log "steam: the conversion of the EN copy alone (passes 1-10, the package; its checks must find nothing)"
    if ! uv run --locked utsusemi convert --game "$GAME_EN" --census-dir "$DATA_OUT/en/census" \
            --inventory "$DATA_OUT/en/inventory/entries.csv" --channels "$DATA_OUT/channels/channels.json" \
            --out "$DATA_OUT/steam"; then  # no MEASURED: the PSP runs measured the HD package's sites, not the EN copy's
        log "steam: conversion FAILED (its findings above)"
        status=1
    fi
    if [[ $status -eq 0 ]]; then log "steam: all green -> $DATA_OUT"; else log "FAILED"; fi
    exit $status
fi
if [[ -z "$GAME_JP" || -z "$GAME_EN" || -z "$KOHD" ]]; then
    echo "usage: make data-check GAME_JP=<the JP HD edition folder> GAME_EN=<Steam folder> KOHD=<patch folder> [DATA_OUT=<dir>]" \
        "[ORACLE_FROM=<earlier DATA_OUT>]" >&2
    echo "   or: make data-check GAME_EN=<Steam folder> [DATA_OUT=<dir>] (the Steam mode: the EN copy alone)" >&2
    echo "data-check: the HD mode needs all three copies (a partial run is not a data check)" >&2
    exit 2
fi
for copy in "$GAME_JP" "$GAME_EN" "$KOHD"; do
    [[ -d "$copy" ]] || { echo "data-check: $copy is not a directory" >&2; exit 2; }
done
# the command table's oracle tables, before any work: DATA_OUT's own, or ORACLE_FROM's where it names one (what needs no
# census of this run; the census's own check is the command-table step's); the full check also the reference's auto and
# skip traces its timeline reads (--traces: DATA_OUT's own, else ORACLE_FROM's; ruling LR-380)
oracle=(--data "$DATA_OUT")
if [[ -n "$ORACLE_FROM" ]]; then
    oracle+=(--from "$ORACLE_FROM")
fi
if [[ "$INPUTS_ONLY" != "1" ]]; then
    oracle+=(--traces)
fi
if ! (cd "$ROOT" && uv run --locked --project converter python -I -B tools/package.py oracle "${oracle[@]}" \
        --preflight); then
    log "the command table's oracle tables refused (the line above)"
    exit 3
fi

"$ROOT/tools/build-openbgi.sh"
cd "$ROOT/converter"
uv sync --locked --quiet
# the measured times the conversions take, refused before any work when of another format than the converter reads
# (an earlier one put its frames to sites by another attribution and carries no misses: lane COSTLOOP; the message
# names the current file)
if [[ -f "$MEASURED" ]] && ! uv run --locked python -I "$ROOT/tools/package.py" measured "$MEASURED"; then
    log "MEASURED refused: $MEASURED"
    exit 3
fi

status=0
run() {
    local label="$1" game="$2"
    shift 2
    log "$label: inventory of $game"
    if ! uv run --locked utsusemi inventory --game "$game" --out "$DATA_OUT/$label/inventory" "$@"; then
        log "$label: inventory FAILED (see $DATA_OUT/$label/inventory/failures.csv)"
        status=1
    fi
    log "$label: census of $game"
    if ! uv run --locked utsusemi census --game "$game" --out "$DATA_OUT/$label/census"; then
        log "$label: census FAILED (see $DATA_OUT/$label/census/census.md)"
        status=1
    fi
}
run jp "$GAME_JP"
# the command table of the JP copy (Stage 1, wave 3): its renderings current, every command of
# the census judged (utsusemi commands --check; the tables come from traces and judgements.json), its oracle tables
# DATA_OUT's own or ORACLE_FROM's, taken when that census is this one (tools/package.py oracle)
log "jp: command table${ORACLE_FROM:+ (its oracle tables from ORACLE_FROM=$ORACLE_FROM)}"
if ! (cd "$ROOT" && uv run --locked --project converter python -I -B tools/package.py oracle "${oracle[@]}"); then
    log "jp: command table FAILED (the lines above; $DATA_OUT/jp/census/commands.md)"
    status=1
fi
# the EN copy's entry names are labelled with the profile key of the JP copy (docs/design/profile.md section 3)
run en "$GAME_EN" --skip-audio "not consumed: audio comes from JP" --jp "$GAME_JP"
# the game profile's tables: current and content-free (Stage 1, wave 4), and the decode digest of each copy
# from the inventories above equal to the profile's (INV-CONV-5)
log "alignment and decode digests: EN and KoHD against JP, compared with the game profile"
if ! uv run --locked utsusemi align --jp "$GAME_JP" --en "$GAME_EN" --kohd "$KOHD" \
        --jp-inventory "$DATA_OUT/jp/inventory/inventory.json" --en-inventory "$DATA_OUT/en/inventory/inventory.json" \
        --out "$DATA_OUT/align" --check; then
    log "alignment or decode digests FAILED (see the FAIL lines above and $DATA_OUT/align/alignment.md)"
    status=1
fi
# the Stage 1 budget projection's folder (replaced by pass 10's budget, DATA_OUT/repro/a/budget.json): never a source
rm -rf "$DATA_OUT/budget"
log "channels: every sound of the JP copy measured (equal channels: stored mono by pass 7)"
if ! uv run --locked utsusemi channels --inventory "$DATA_OUT/jp/inventory/inventory.json" --game "$GAME_JP" \
        --out "$DATA_OUT/channels"; then
    log "channels FAILED"
    status=1
fi
# the fast path's stamp of these inputs (tools/package.py inputs: per step the digest of what made its output), written
# only when every input step passed; a stale stamp is removed first, so a failed run leaves none
rm -f "$DATA_OUT/inputs.json"
if [[ $status -eq 0 ]]; then
    log "inputs: their stamp for the fast package (DATA_OUT/inputs.json)"
    if ! (cd "$ROOT" && uv run --locked --project converter python -I -B tools/package.py inputs --data "$DATA_OUT" \
            --write); then
        log "inputs stamp FAILED"
        status=1
    fi
fi
if [[ "$INPUTS_ONLY" == "1" ]]; then
    if [[ $status -eq 0 ]]; then log "inputs green -> $DATA_OUT (INPUTS_ONLY: not an acceptance check)"; else log "FAILED"; fi
    exit $status
fi
log "lowering, texts, layout, timeline, framing, masks, cross-fades, diffusion, hard light, scale, routing, working set, preload and cost: passes 1-10 over the JP copy (IR units, counts, use_min, tracks, pages, INV-CONV-3, the replay, the clock, the masked sprites and pair tables, INV-GPU-6, the mixer, INV-MEM-3, INV-IO-1, INV-TIME-3)"
if ! uv run --locked utsusemi lower --game "$GAME_JP" --census-dir "$DATA_OUT/jp/census" \
        --inventory "$DATA_OUT/jp/inventory/entries.csv" --align "$DATA_OUT/align" --traces "$DATA_OUT/jp" \
        --channels "$DATA_OUT/channels/channels.json" \
        --en-inventory "$DATA_OUT/en/inventory/entries.csv" --en-game "$GAME_EN" --out "$DATA_OUT/ir" \
        ${measured[@]+"${measured[@]}"}; then
    log "lowering FAILED (see $DATA_OUT/ir/lower.json)"
    status=1
fi

# the face hints of the shown pictures detected again and compared with the profile's (decision D2 of wave 4: two runs
# equal; the alignment runs again with them, as `align` is the one writer of the profile's tables)
log "hints: the shown pictures' faces and text regions detected again, compared with the profile's hints.json"
if ! uv run --locked utsusemi align --jp "$GAME_JP" --en "$GAME_EN" --kohd "$KOHD" \
        --jp-inventory "$DATA_OUT/jp/inventory/inventory.json" --en-inventory "$DATA_OUT/en/inventory/inventory.json" \
        --out "$DATA_OUT/align" --shown "$DATA_OUT/ir/shown.json" --check; then
    log "hints FAILED (see the FAIL lines above; a drifted hints.json: run align --shown without --check)"
    status=1
fi

# T-REPRO (testing.md): three conversions, every file each writes compared byte for byte (the packs, the manifest, the
# budget, the IR documents: a verdict that depends on a set's order may reach no pack, ruling LR-368)
log "T-REPRO: the copies converted under two hash seeds with clean caches and a third through the first one's cache"
repro="$DATA_OUT/repro"
rm -rf "$repro"
copies=(--game "$GAME_JP" --en-game "$GAME_EN" --census-dir "$DATA_OUT/jp/census"
    --inventory "$DATA_OUT/jp/inventory/entries.csv" --en-inventory "$DATA_OUT/en/inventory/entries.csv"
    --align "$DATA_OUT/align" --traces "$DATA_OUT/jp" --channels "$DATA_OUT/channels/channels.json"
    ${measured[@]+"${measured[@]}"})
# a conversion whose pass checks fail still writes and re-reads its package (`convert`'s doc): its packages are compared
# all the same (the lowering step above names those checks), and one that wrote no manifest fails T-REPRO
converted=1
for run in a:1:a b:2:b c:3:a; do
    IFS=: read -r name seed cache <<< "$run"
    if ! PYTHONHASHSEED="$seed" uv run --locked utsusemi convert "${copies[@]}" --out "$repro/$name" \
            --cache "$repro/cache-$cache"; then
        log "T-REPRO: conversion $name (hash seed $seed) exited non-zero"
        status=1
    fi
    if [[ ! -f "$repro/$name/manifest.json" ]]; then
        log "T-REPRO: conversion $name (hash seed $seed) wrote no package"
        converted=0
    fi
done
if [[ $converted -eq 1 ]]; then
    files=$(cd "$repro/a" && find . -type f | LC_ALL=C sort)
    same=1
    for name in b c; do
        if [[ "$(cd "$repro/$name" && find . -type f | LC_ALL=C sort)" != "$files" ]]; then
            log "T-REPRO: conversion $name wrote other files than conversion a"
            same=0
        fi
    done
    for f in $files; do
        for name in b c; do
            if [[ -f "$repro/$name/$f" ]] && ! cmp -s "$repro/a/$f" "$repro/$name/$f"; then
                log "T-REPRO: ${f#./} of conversion $name differs from conversion a's"
                same=0
            fi
        done
    done
    if [[ $same -eq 1 ]]; then
        log "T-REPRO: $(echo "$files" | wc -l | tr -d ' ') files byte-identical in the three conversions"
        rm -rf "$repro/b" "$repro/c" "$repro/cache-b"
    else
        status=1
    fi
else
    status=1
fi

# the game-derived numbers no other output carries (tools/data_facts.py -> DATA_OUT/facts.json)
log "facts: game-derived numbers the design cites"
if ! (cd "$ROOT" && uv run --locked --project converter python -I -B tools/data_facts.py "$DATA_OUT"); then
    log "facts FAILED"
    status=1
fi

# G-DATA-2 (ruling LR-77): no game file name or asset key in the repository; the citations within their census files;
# the gate's denylist finds every name of the copies
log "names: the repository against the copies' file and asset names (G-DATA-2)"
NAMES_IN=(--data "$DATA_OUT" --kohd "$KOHD" --copy "$GAME_JP" --copy "$GAME_EN")
if ! (cd "$ROOT" && uv run --locked --project converter python -I -B tools/gamenames.py scan "${NAMES_IN[@]}" \
        && uv run --locked --project converter python -I -B tools/gamenames.py names --check "${NAMES_IN[@]}"); then
    log "names FAILED (the G-DATA-2 lines above; a name is printed only as its file's hash)"
    status=1
fi

# the PSP's measured times a player's conversion takes (the game profile's measured.json, lane PUBLISH): the ones this
# conversion took (MEASURED), else tools/shipmeasured.py MEASURED writes them
log "measured times: the profile's shipped file against $MEASURED"
if ! (cd "$ROOT" && uv run --locked --project converter python -I -B tools/shipmeasured.py "$MEASURED" --check); then
    log "measured times FAILED (tools/shipmeasured.py $MEASURED writes the profile's copy)"
    status=1
fi

# the design's Stage 1 citations [s1:...] against these outputs, and the coverage map against the
# census of commands.json (lint.py cite and coverage with --data; docs/design/generated-docs.md
# section 2, testing.md T-DATA-CENSUS)
log "lint: [s1:] citations and the census coverage against $DATA_OUT"
if ! (cd "$ROOT" && uv run --locked --project converter python -I -B tools/lint.py cite coverage --data "$DATA_OUT"); then
    log "lint FAILED"
    status=1
fi

# the coverage map with the census's call counts (generated-docs.md section 1; outside the repository)
log "docs: the coverage map with call counts"
if ! (cd "$ROOT" && uv run --locked --project converter python -I -B tools/gendocs.py --data "$DATA_OUT"); then
    log "docs FAILED"
    status=1
fi

# the specs' derived values whose inputs are Stage 1 outputs (ruling C1; tools/codegen.py --data)
log "specs: derived values against $DATA_OUT"
if ! (cd "$ROOT" && uv run --locked --project converter python -I -B tools/codegen.py --check --data "$DATA_OUT"); then
    log "specs FAILED"
    status=1
fi

if [[ $status -eq 0 ]]; then
    log "all green -> $DATA_OUT"
else
    log "FAILED"
fi
exit $status
