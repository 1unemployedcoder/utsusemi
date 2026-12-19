<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Publishable game profile

The game profile is what the BGI front end knows about Subarashiki Hibi that is not the game
itself: command meanings in our own words, alignment tables, the UI list, the picture sources,
the decode digests of the copies, and (later) the framing decisions, face hints and per-site
choices of the conversion. It lives in the repository
(`converter/src/utsusemi/bgi/profiles/subahibi/`; the machinery that writes it is
`utsusemi.bgi.profile`, the schemas of its tables `utsusemi.bgi.profile_schema`) and is published
with the code. Every table has one declared writer, beside its schema in one table
(`profile_schema.TABLES`, ruling LR-366), and only that writer's own check compares it: `utsusemi align` writes the
alignment tables, `ui.json`, `pictures.json`, `decode.json`, `hints.json` and `dispatch.json`, validating every table against its schema
and searching it for the key's secrets (§3) before writing anything, and its drift check (`--check`) and its removal of
stale tables touch only those; the frame-review page (`utsusemi frame-review`, decision D5 of wave 4) writes the owner's
framing decisions, `framing.json`, validated and written atomically; `tools/gamenames.py names --write` writes the
gate's denylist of game names, `names.json`, through the same validating writer (its `--check`);
`tools/steamprofile.py write` writes `hints-steam.json` and `framing-steam.json` (its `--check`, the regeneration
check); the menu-review page (`utsusemi menu-review`) writes `menu_offsets.json` (`utsusemi.ir.menupos`'s validation);
the picture-review page (`utsusemi picture-review`) has no table of its own: it writes the owner's choices into the
rows of `pictures.json` (`Table.decider`; `utsusemi.bgi.picture_choices`, validated and atomic), which `align`, that
table's writer, reads back and keeps;
`tools/shipmeasured.py` writes `measured.json` (its `--check`).
A file no writer declares fails every one of these checks.

| Table | What | Written from |
|---|---|---|
| `alignment/en/<hash>.json`, `alignment/kohd/<hash>.json` (the hash of the file's name), `alignment/summary.json` | the EN <-> JP alignment of every text unit (offsets, the hashes of the voice IDs, keyed text hashes, the translated side's own cursor placements as coordinates: `en_cursor`, format `utsusemi-alignment/3`) and its coverage | the copies' scenario files |
| `ui.json` | the UI-visible strings and pictures the port must render (files by the hashes of their names, pictures by the hashes of their source keys) | the copies' scenario files and pictures |
| `pictures.json` | the class, source copy and review reason of every picture that differs between the copies (ADR-0088), by the hashes of its lookup group and label, and who decided the source over the class: the owner, or the port's interface for a picture it lays out | the copies' pictures; the owner, through the picture-review page |
| `decode.json` | per copy (JP, EN), the decode digest — a SHA-256 over the SHA-256 of every decoded CompressedBG picture and BF_Movie frame, in archive order (`utsusemi.bgi.decode_digest`) — and the count of its items of each kind; no per-entry hash, no name (INV-CONV-5, [T-DECODE-ID](testing.md#t-decode-id)) | the copies' inventories (their decode pass) |
| `hints.json` | per picture the timeline shows, by the FNV-1a 64 of its source key: the copy shown, its size, its face boxes and its text regions in its own pixels (decisions D2 and D3 of wave 4; `utsusemi.bgi.hints`; the detector `utsusemi.bgi.faces`) | the copies' pictures, through `utsusemi align --shown` (the shown pictures: `utsusemi lower`'s `shown.json`) |
| `framing.json` | per shot, by its stable name (its unit's file hash and the source offset of its transition's command, or of the last source-command op before a transition no command made with its ordinal after it; `utsusemi.ir.framing.names`, ruling W4-R5): the owner's camera, its mode and offsets, and whether he decided it for that shot alone over its review group's decision (decision D5 of wave 4; `utsusemi.bgi.decisions`); per movie, by the FNV-1a 64 of its source key, the owner's aspect: the crop of a band (its first source row; none: the middle), a stretch or a fit with bars (ADR-0035, ruling LR-144) | the owner, through the frame-review page |
| `names.json` | the gate's denylist of game names ([G-DATA-2](style.md#g-data-2)): the keyed hash (HMAC-SHA-256 under the names key, which lives only on the owner's Mac; its check value beside) of every name of the copies its token search must find (none holding another listed name or the game's voice-id form, no English word bare) and the search's bounds, the longest ASCII and the longest wide name in characters (`tools/lintkit/names.py`) | the copies' inventories, archives and the KoHD folder, through `tools/gamenames.py names --write` (data-check: `names --check`) |
| `hints-steam.json`, `framing-steam.json` | the Steam mode's (the EN copy alone, ruling LR-336; `utsusemi.bgi.copyset`): the hints of the EN pictures its timeline shows that `hints.json` has no row of, and the owner's cameras of `framing.json` carried to the EN copy's shots that show the same pictures (`utsusemi.bgi.steammap`), with the movies' aspects; same schemas as `hints.json` and `framing.json` | both copies, through `tools/steamprofile.py write` |
| `menu_offsets.json` | per conversion source and menu screen, the owner's offsets of its buttons (ruling LR-356; `utsusemi.ir.menupos`: screen and role names, setting, value, page, row and slot numbers, px) | the owner, through the menu-review page |
| `dispatch.json` | per copy, the dispatch facts of the reference's scan (lane PUBLISH; `utsusemi.bgi.dispatch`: per token its module's name hash and the values its handler pops and pushes), so that a player's conversion needs no reference | the copies, through `utsusemi align` (a check with `--profile-dispatch` reads them back) |
| `measured.json` | the PSP runs' GE times by site the package's cost pass takes (lane PUBLISH, `utsusemi-measured/5`: hashes and numbers), so that a player's conversion takes the same remedies | the owner's PSP runs, through `tools/shipmeasured.py` |
| `judgements/`, `archives.py`, `steam.py` | the commands' meanings; the archive precedence (ADR-0090); what the Steam mode knows of the EN copy beyond its files (its movie archive, its broken voice, the skip pacing it takes) | written by hand |

## 1. The rule

The profile contains only:
- **identifiers**: census tokens; every name of the game - a scenario file, an archive, an entry, a voice ID, a
  picture, a source asset key - only as its FNV-1a 64 (`utsusemi.common.name_hash` of the name in lower case,
  `key_hash` of a key; [G-DATA-2](style.md#g-data-2), ruling LR-77: names are game data);
- **hashes**: keyed text hashes (§3), file SHA-256s, the decode digest of each copy (one SHA-256
  over all its decoded pictures and frames);
- **numbers**: offsets, counts, coordinates (camera rectangles, face hints, text regions),
  enum values;
- **our own words**: meanings, notes, reasons.

Never: game text in any language (lines, names, readme text), pictures or parts of pictures,
sounds, scripts, or anything decodable into them.

## 2. Automatic checks

| Check | Where | What |
|---|---|---|
| ASCII only, every table valid against its schema (enumerated, typed schemas with no field a text or a piece of the key could occupy: strings are enum values, identifiers matching `[A-Za-z0-9_-]{1,40}`, hex hashes of exactly the published width or source asset keys; numbers are bounded counts or short decimals; a path no schema covers is refused) | gate: `tests/test_profile.py` (exists: `test_every_profile_file_is_ascii`, `test_every_profile_table_is_valid_and_canonical`, `test_validator_accepts_a_table_and_rejects_text`, `test_summary_and_ui_schemas_are_enumerated`, `test_decode_schema_is_enumerated`, `test_write_refuses_content`; a decode digest is as wide as the key in hex, so the search of §3 is what refuses one that is the key: `test_align_refuses_a_decode_digest_that_carries_the_key`) | no text can be written |
| no string of the judgements equals a text the tables hash | data-check: `align --check` (the keyed hashes of §3 need the JP copy); gate: `test_judgement_strings_are_not_hashed_texts` proves the search on a synthetic profile | our words are not quotations |
| every string of the profile searched in every game text (JP, EN, KoHD) | data-check: `align --check` (exists) | no quotation slipped in |
| the decode digest of each copy, computed by its inventory with the current decoder, equals `decode.json` | data-check: `align --check` with both inventories (a difference names the copy and both values); `align` writing the profile refuses, the same way, to re-record a digest that differs from the recorded one unless given `--accept-decode-change` — the decoder's output changed on purpose: record it, the change shows in the diff of `decode.json` (a first write needs no option); gate: `converter/tests/test_decode_digest.py`, `tools/tests/test_decode_id.py` | the decoder's output did not change (INV-CONV-5), and regenerating the profile cannot make a change pass |
| framing data: `hints.json`, `framing.json` | gate: their schemas (numbers, key hashes and shot names only; `converter/tests/test_faces.py`, `converter/tests/test_framing.py`) and the tests above over every table; data-check: `align --check --shown` detects the hints again and compares them (two runs equal), and pass 5 (`utsusemi lower --traces`) fails when hints.json does not cover exactly the pictures the IR shows | rectangles and ids only |

## 3. Short-line hashes are guessable — fix before publishing

Before R-13, `text_hash(text)` was `sha256(utf-8(text))[:16 hex]` (`align_units.py` before wave 1,
part B, of the rework). For short lines (a word, an interjection, punctuation) the input space is small: anyone can
hash every short string and recover those lines from the published tables. Each recovered line
is tiny, but it is game text, and publishing it breaks the rule.

Change (R-13), before the first publication (done in wave 1, part B: `utsusemi.bgi.profile`,
`derive_key` and `ProfileKey`; every hash of a game string the profile holds is keyed, the labels of
non-ASCII entry names in the asset keys included):
- `key = SHA-256("utsusemi-profile-key-v1" ‖ the decoded bytes of every JP scenario file,
  concatenated in file-name order)` (the names compared in lower case, as the tables name the files). These bytes are never published; the profile publishes
  per-file SHA-256 values of the same files (`jp_sha256`), but the key is a hash of a different,
  domain-separated input, so it cannot be computed from them (SHA-256 offers no way from H(x)
  to H(prefix ‖ x ‖ y)).
- `text_hash(text) = HMAC-SHA-256(key, utf-8(text))[:8 bytes]`.
- The profile publishes only a **check value**, `HMAC-SHA-256(key, "utsusemi-profile-check")`
  prefix, so that `align --check` can tell "wrong copy" from "drift"; it publishes nothing else
  derived from the key or from the key's input as a whole (no archive hash).
- Whoever owns the game derives the same key from their copy and can verify and use the tables;
  without the game the hashes reveal nothing, whatever the line's length.
- Collision behaviour is unchanged (64 bits per hash [s:modules:converter.bgi.params.profile_hash_bits=64] within one file's table).
- Tests: (1) the regenerated profile passes the checks of §2; (2) the unkeyed hash of a
  synthetic short line does not appear in a table built with the key; (3) the key test: on a
  synthetic game, derive the key, write the profile, then search every file of the repository
  for the key, every HMAC intermediate and the SHA-256 of the concatenated input — none may
  appear — and check that the derivation function accepts only raw scenario bytes (its input
  type is never written by the profile writer) (INV-DATA-4; `converter/tests/test_profile.py`).
