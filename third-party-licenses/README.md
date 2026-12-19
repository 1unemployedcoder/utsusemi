<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Third-party notices of the EBOOT and the font pack

The Utsusemi EBOOT links code that is not this project's: the PSPSDK libraries (libcglue and the
firmware import stubs) and newlib (libc, libm). Their licences require the
binary to carry their notices, so a release ships this folder next to the EBOOT. Nothing here
covers a file of this repository; the repository's own licences are in `../LICENSES/`
(`../docs/design/provenance.md` §3).

| Folder | Library | Notice file |
|---|---|---|
| `pspsdk/` | PSPSDK, libcglue included (it ships in PSPSDK's own library folder, with no notice of its own) | `LICENSE` |
| `newlib/` | newlib (libc, libm) | `COPYING.NEWLIB` |
| `noto-sans/` | Noto Sans, the provisional Latin face (SIL OFL 1.1; decision D2 of wave 3) | `LICENSE` |
| `noto-sans-jp/` | Noto Sans JP, the provisional CJK face (SIL OFL 1.1; decision D2 of wave 3) | `LICENSE` |
| `freetype/` | FreeType, inside the player's bundle in freetype-py's wheel (the FreeType licence) | `LICENSE` |
| `harfbuzz/` | HarfBuzz, inside the player's bundle in freetype-py's wheel ("Old MIT") | `COPYING` |

The two library notices are copied byte for byte from the pinned PSPDEV release (`../tools/versions.toml`),
where they live under `psp/share/licenses/`; the folder names follow PSPDEV's own
`psp-create-license-directory`. That tool also adds pthread-embedded, which the engine does not
link (ADR-0089, checked by `lint.py link`), so it is absent here.

FreeType and HarfBuzz are compiled into the library freetype-py's wheel carries (the versions its
`setup-build-freetype.py` names, checked by `bundle.py check`), and the wheel holds the text of neither: these are the
files `docs/FTL.TXT` (tag `VER-2-13-2`) and `COPYING` (tag `8.3.0`) of their repositories, byte for byte. The texts of
the bundle's other parts (CPython and what it links, the Python packages) come from their own pinned archives
(`../tools/bundlekit/assemble.py`).

The fonts the font pack is made from are not in this repository either: `tools/setup.sh --install`
fetches them from the URLs pinned in `../tools/versions.toml` (`[font_latin]`, `[font_cjk]`, `[font_latin_bold]`, `[font_cjk_bold]`) and the
converter refuses a file whose SHA-256 differs (ADR-0048). Their licence must travel with them, so a
release ships these two notices with the font pack. Each is the font repository's own licence file at
the pinned release, byte for byte: Noto Sans's `OFL.txt` (latin-greek-cyrillic, tag `NotoSans-v2.015`)
and Noto Sans CJK's `LICENSE` (noto-cjk, tag `Sans2.004`), named `LICENSE` here so that REUSE, which
would otherwise read a notice as a file of this repository, leaves it alone. The OFL text is not in
`../LICENSES/`: no file of this repository is under the OFL, and REUSE fails on a licence text no file
uses (`../docs/design/provenance.md` §3). The owner replaces both faces at the Stage 3 slice (a new pin,
a new notice).
