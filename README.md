<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Utsusemi

Utsusemi ports the visual novel *Subarashiki Hibi* to the PSP-3000. It has two parts:

- **The runtime** (`engine/`, C11, PSPSDK, sceGu). It plays a meaning-level bytecode on the PSP and knows nothing
  of the original engine.
- **The converter** (`converter/`, Python with two C extensions). It runs on your computer and turns *your own*
  copies of the game into packs for the runtime: pictures, voices, movies and script, laid out for 480×272.

Both sides use code generated from the same specs (`spec/`). The converter writes exactly the bytes that the runtime
decodes.

## What this repository is not

- **It holds no game data.** No byte of the game is in this repository: no archive, script, picture, sound,
  movie, text or file name. Nothing derived from the game is here either. The game profile
  (`converter/src/utsusemi/bgi/profiles/subahibi/`) holds only identifiers, hashes, offsets, coordinates and our
  own words. The gate checks this rule on every file (G-DATA-2, `docs/design/style.md`).
- **It is not a copy of the game.** You bring your own legally obtained copies. The converter reads them on your
  machine, and its output stays on your machine and your memory card. Do not share converted packs.
- **It is not finished.** It is a work in progress. The design (`docs/design/`) says what is measured and what is
  still open.

## The copies the converter reads

- the Japanese HD edition of *Subarashiki Hibi* (version 1.647);
- the English release on Steam, with JAST's full-content patch applied. An unpatched Steam folder is refused;
- optionally, the KoHD English fan patch folder.

The profile records hashes of the editions it was built from. `make data-check` compares each copy with them and
stops with a message that names the check that failed (`utsusemi align --check`).

## Requirements

- macOS on Apple silicon. The pinned toolchains are arm64 builds; other hosts are not supported yet.
- [uv](https://docs.astral.sh/uv/) runs every Python tool. Use the interpreter in `converter/.python-version` and the
  lock in `converter/uv.lock`.
- Homebrew provides the encoders and GNU make: `ffmpeg`, `lame`, `x264`, `make`. The converter uses only the
  versions pinned in `tools/versions.toml`.
- The PSPDEV toolchain (`~/pspdev`), the release pinned in `tools/versions.toml`, to build the EBOOT.
- PPSSPP's headless build (`tools/build-ppsspp-headless.sh` builds it into `.tools/`). It is used for the gate's
  smoke runs.
- A PSP-3000 that runs homebrew under custom firmware (ARK-4). The EBOOT asks for the extra RAM (`MEMSIZE=1`).

`tools/setup.sh` checks this machine against the pins. `tools/setup.sh --install` fetches what is missing: the
PSPDEV release, the fonts and the pinned tools. No install happens without `--install`.

## Build and check

```sh
tools/setup.sh --install      # the pinned toolchains, fonts and tools
make quick                    # format, static checks, lint, specs, generated docs, host and converter tests
make check                    # the gate: quick + sanitizer tests, EBOOT builds, analyzers, PPSSPP smoke runs
```

`make check` is the single gate. Every check prints one line per violation:
`path:line: RULE-ID message (docs/design/<doc>.md#<anchor>)`.

## For players: make the PSP version from your copies

Download the patcher for your system from the project's releases page: a folder with everything in it but the game and
the encoders, with its own guide (`PLAYER-GUIDE.txt`). It is for a Mac with Apple silicon (macOS 14 or later) and for
64-bit Windows. `tools/bundle.py` makes it. From a checkout of this repository the same patcher is:

```sh
uv run --locked --project converter utsusemi-patcher       # the window: version, folders, KoHD box, Make
# or the same from the command line:
uv run --locked --project converter utsusemi make-psp --version hd+steam|steam \
    [--jp <the JP HD copy>] --en <the EN Steam copy> [--kohd <the KoHD patch folder>] \
    --out <a new folder> --eboot <EBOOT.PBP, the runtime's product build> [--any-homebrew-version | --fetch-encoders]
```

`make-psp` needs no developer tool. It reads the dispatch facts, the skip pacing and the PSP's measured times from
the game profile. Before anything else it checks every scenario file of your copies against the profile's hashes;
a wrong or unpatched copy is refused within seconds, and the message names the check that failed. Without the KoHD
patch, the KoHD chapter is left out: there is no title button for it. The result is `<out>/PSP/GAME/utsusemi`; copy
`<out>/PSP` to the memory card's root. The PSP lists it as Subarashiki Hibi, with an icon and a background that
`make-psp` cuts from your copy's title screen; the program you download holds no picture of the game.

Encoders: macOS needs Homebrew for them (`brew install ffmpeg lame x264`). This is a known compromise: there are no
pinned macOS builds yet. `--any-homebrew-version` uses whatever versions your Homebrew has installed. On Windows, `--fetch-encoders` downloads pinned builds from their publishers into your user data
folder and checks each by its SHA-256 (`tools/versions.toml` `[player_encoders]`). It shows each tool's licence
notice and keeps a copy of it. Utsusemi does not redistribute these programs. Either way, the package's manifest
records which versions were used.

The Steam version (`--version steam --en <the EN Steam copy>`) needs only the patched Steam copy. It has known
gaps: there is no gallery, the host run stalls briefly at session starts, and it has not yet been run on a PSP.

## Convert your copies and put them on the PSP (developers)

```sh
# the converter's inputs and acceptance checks, on your copies; all outputs go outside the repository
make data-check GAME_JP=<the JP HD copy> GAME_EN=<the EN Steam copy> KOHD=<the KoHD patch folder> DATA_OUT=<dir>

# one conversion, its host run and smoke checks, and the memory card tree OUT/tree
tools/package.sh run --inputs <DATA_OUT> --out <OUT> --game <the JP HD copy> --en-game <the EN Steam copy>
```

Copy `OUT/tree/PSP/GAME/utsusemi/` to the memory card's `PSP/GAME/` folder. If you develop over PSPLink,
`tools/psp.sh deploy --port N` copies only what changed.

Some steps of `data-check` need the OpenBGI reference tools (`make openbgi`, `make player`). They are built from
source with the patches in `tools/patches/openbgi/`. Those patches are GPL-2.0-only and are never linked into or
shipped with the runtime or the converter.

## Working on it

Read `AGENTS.md` first. It covers the data rule, the clean-room rule for GPL sources, the commands, where each fact
lives, and the recipes for adding an op, a module or an error code. Then read `docs/design/README.md`. See
`CONTRIBUTING.md`.

Some design documents cite commits by a short id in parentheses. Those ids belong to the project's private
development history, which this repository does not contain. The repository starts from one fresh commit.

## Licence

MIT (`LICENSE`), for every file of this repository except `tools/patches/openbgi/`, which is GPL-2.0-only
(`LICENSES/GPL-2.0-only.txt`). Each file names its licence in an SPDX header or in `REUSE.toml`. Third-party parts
are listed in `NOTICE`.

*Subarashiki Hibi* and its contents belong to their rights holders. This project is not affiliated with them.
