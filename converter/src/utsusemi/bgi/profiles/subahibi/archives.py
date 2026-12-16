# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""How this game's engine finds an entry among a copy's archives: the archive precedence of ADR-0090,
which utsusemi.bgi.assets applies. Measured on the project's reference engine - OpenBGI with this
repository's patches, run as a black box (its traces; no code read) - not on BGI itself, on 2026-11-29,
in wave 1 of the converter rework:

- Every load the traces of the JP copy show hands the engine an archive argument and the entry name:
  a pattern for scenario files (`data01xxx.arc`), pictures (`data02xxx.arc`), sound effects
  (`data03xxx.arc`), voices (`data04xxx.arc`), music and ambient sounds (`data05xxx.arc`); one archive
  for the system pictures, the system programs (SYSTEM_PROGRAMS below) and a movie (its own archive).
- Only the archives a pattern matches are searched: in a view of the JP copy, a name held only by two
  `data04` archives is reported missing under `data05xxx.arc` (the engine's file-exists check returns
  0). So a name in two groups is two assets, not one shadowing the other.
- The matching archives are searched in name order and the first that holds the name wins: three
  synthetic archives of the `data01` group, each holding a probe scenario of one name and its own size,
  created in another order than their names and listed by the file system in a third, always loaded
  the copy of the first name. The probe's archive names differed only in their digits (as every archive
  name of the copies a pattern matches does); an order between other characters was not probed.
- Inside one archive the first entry of a name wins (two probe entries of one name in one archive: the
  first was loaded).
- Case: not measured. In neither copy do two entries of one group differ only in case, so no lookup
  depends on it: utsusemi.bgi.assets refuses a copy where two do (the rule would have to be measured
  first) rather than assume one, and looks a name up without regard to its case (a request whose case
  differs from its entry's finds the one entry of that name in the group; how the engine treats such a
  request is not measured either).

A lookup group is therefore what a load names: a pattern's matching archives, or one archive. An archive
no pattern matches is reached only by its own name; a movie is played by a load that names the archive
holding it, so a movie entry is searched in that archive alone as well as in its pattern's archives (an
entry is loaded when it is the first of its name in any of its lookup groups).
"""

# the archive patterns the system programs name, and what is loaded through each (our words)
PATTERNS = {
    "data01xxx.arc": "scenario",
    "data02xxx.arc": "picture",
    "data03xxx.arc": "sound_effect",
    "data04xxx.arc": "voice",
    "data05xxx.arc": "music_and_ambient",
}
WILDCARD = "x"  # a pattern character that matches any one character of an archive name
ARCHIVE_ORDER = "name"  # the archives a pattern matches are searched in ascending name order
ENTRY_ORDER = "first"  # inside one archive, the first entry of a name counts
NAME_CASE = "unmeasured"  # two names of one group that differ only in case: refused (see the module text)
# the entry kinds whose load names the archive that holds them (our words): such an entry is searched in
# that archive alone as well as in its pattern's archives
NAMED_BY_LOAD = ("movie",)
# the archives the code names by themselves, by the hash of their names (utsusemi.common.name_hash; ruling LR-77: a
# game file's name is game data): the system programs (the dispatch table, the command handlers), the second archive
# of programs the census decompiles, and the system pictures
SYSTEM_PROGRAMS = "d2b5a43f860bfaff"
SYSTEM = "56aeb7d81c0a8f32"
SYSTEM_PICTURES = "87fc31b1bed43bdb"
