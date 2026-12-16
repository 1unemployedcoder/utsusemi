// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// pack.h: the packs opened and validated at boot, their indices, asset lookup, chunk reads, the script
// directory's header and the check after a reopen. The tables are written by the main thread at boot and
// only read afterwards; the header scratch buffer is boot's, then the loader's (the loader starts after
// boot, so the two never overlap).

#include "pack/pack.h"

#include <stdbool.h>
#include <stddef.h>

#include "base/base.h"
#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "io/io.h"

#define FILES  US_BUDGET_IO_FILES_MAX
#define SECTOR US_FORMATS_META_SECTOR
#define HEADER ((uint32_t)sizeof(us_pack_header_t))
#define ENTRY  ((uint32_t)sizeof(us_pack_index_entry_t))
// The fixed values of spec/formats.toml pack.header (`magic`, `version`) and the class names of pack.classes, by
// class number (the file names of pack.file_name), as codegen emits them (us_formats.h).
#define VERSION US_FORMATS_PACK_HEADER_VERSION_VALUE
static const uint8_t MAGIC[] = US_FORMATS_PACK_HEADER_MAGIC_VALUE;
static const char *const CLASS_NAMES[] = US_ASSET_CLASS_NAMES;
// One past the highest class number.
#define CLASSES ((uint32_t)(sizeof CLASS_NAMES / sizeof CLASS_NAMES[0]))

// One open pack file: a part of a class.
typedef struct pack_file_t {
    us_io_file_t io;
    uint32_t cls;
    uint32_t part;
    uint32_t first;       // index of its first asset within the class
    uint32_t count;       // its assets
    uint32_t data_offset; // where its data starts
    uint32_t header_crc;  // the header boot validated (us_pack_recheck compares)
    const uint8_t *index; // count entries of ENTRY bytes, as read
} pack_file_t;

// A class: its parts are files first .. first + parts - 1.
typedef struct pack_class_t {
    uint32_t first;
    uint32_t parts;
    uint32_t count; // the class's assets over every part
} pack_class_t;

static struct {
    pack_file_t file[FILES];
    uint32_t files;
    pack_class_t cls[CLASSES];
    uint8_t package_id[sizeof(((us_pack_header_t *)NULL)->package_id)];
    us_dma_buf_t scratch; // one header
} s;

// `<root><class><part:02>.usp` into `out` (US_IO_PATH_BYTES, asserted).
static void make_path(char *out, const char *root, uint32_t cls, uint32_t part) {
    uint32_t n = 0;
    for (const char *p = root; *p != '\0'; p++) {
        US_ASSERT(n + 1u < US_IO_PATH_BYTES);
        out[n++] = *p;
    }
    for (const char *p = CLASS_NAMES[cls]; *p != '\0'; p++) {
        US_ASSERT(n + 1u < US_IO_PATH_BYTES);
        out[n++] = *p;
    }
    const char tail[] = {(char)('0' + part / 10u % 10u), (char)('0' + part % 10u), '.', 'u', 's', 'p', '\0'};
    for (uint32_t i = 0; i < sizeof tail; i++) {
        US_ASSERT(n < US_IO_PATH_BYTES);
        out[n++] = tail[i];
    }
}

// The header's own checks (formats.toml pack.header): magic, version, zero padding, its CRC.
static bool header_holds(const uint8_t *p, const us_pack_header_t *h) {
    bool ok = h->version == VERSION;
    for (uint32_t i = 0; i < sizeof MAGIC; i++) {
        ok = ok && h->magic[i] == MAGIC[i];
    }
    for (uint32_t i = 0; i < sizeof h->pad; i++) {
        ok = ok && h->pad[i] == 0u;
    }
    // the CRC of the whole header with its own field zeroed
    static const uint8_t zero[sizeof h->header_crc32] = {0};
    const uint32_t at = (uint32_t)offsetof(us_pack_header_t, header_crc32);
    uint32_t crc = us_base_crc32(0, p, at);
    crc = us_base_crc32(crc, zero, (uint32_t)sizeof zero);
    crc = us_base_crc32(crc, p + at + sizeof zero, HEADER - at - (uint32_t)sizeof zero);
    return ok && crc == h->header_crc32;
}

static bool same_id(const us_pack_header_t *h) {
    bool same = true;
    for (uint32_t i = 0; i < sizeof s.package_id; i++) {
        same = same && h->package_id[i] == s.package_id[i];
    }
    return same;
}

// Reads the header of `f` into the scratch buffer and checks it as part `part` of `cls` whose earlier parts
// hold `first` assets: US_E_PACK_MAGIC for a header that does not hold, US_E_PACK_MISMATCH for another
// package's (against the id boot kept, once there is one).
static us_err_t read_header(us_io_file_t f, uint32_t cls, uint32_t part, uint32_t first, bool have_id,
                            us_pack_header_t *h) {
    const us_err_t err = us_io_read(f, 0, &s.scratch, 0, HEADER);
    if (err != US_OK) {
        return err;
    }
    const uint8_t *p = s.scratch.ptr;
    us_pack_header_read(p, h);
    if (!header_holds(p, h)) {
        return US_E_PACK_MAGIC;
    }
    if (have_id && !same_id(h)) {
        return US_E_PACK_MISMATCH;
    }
    const bool layout = h->class == cls && h->part == part && h->asset_first == first && h->index_offset >= HEADER &&
                        h->data_offset % SECTOR == 0u && h->asset_count <= (UINT32_MAX - h->index_offset) / ENTRY &&
                        h->index_offset + h->asset_count * ENTRY <= h->data_offset;
    return layout ? US_OK : US_E_PACK_MAGIC;
}

// Reads and checks the index of `f` (its CRC, every entry inside a FAT32 file) into `arena`.
static us_err_t read_index(us_mem_arena_t *arena, pack_file_t *f, const us_pack_header_t *h) {
    f->index = NULL;
    if (h->asset_count == 0u) {
        return h->index_crc32 == 0u ? US_OK : US_E_PACK_MAGIC; // the CRC of no bytes
    }
    const uint32_t bytes = h->asset_count * ENTRY;
    us_dma_buf_t buf;
    us_err_t err = us_mem_arena_take_dma(arena, bytes, &buf);
    for (uint32_t at = 0; err == US_OK && at < bytes; at += US_IO_CHUNK_BYTES) {
        const uint32_t n = bytes - at < US_IO_CHUNK_BYTES ? bytes - at : US_IO_CHUNK_BYTES;
        err = us_io_read(f->io, h->index_offset + at, &buf, at, n);
    }
    if (err != US_OK) {
        return err;
    }
    const uint8_t *index = buf.ptr;
    if (us_base_crc32(0, index, bytes) != h->index_crc32) {
        return US_E_PACK_MAGIC;
    }
    for (uint32_t i = 0; i < h->asset_count; i++) {
        us_pack_index_entry_t e;
        us_pack_index_entry_read(index + (uintptr_t)i * ENTRY, &e);
        const uint64_t end = (uint64_t)h->data_offset + (uint64_t)e.sector * SECTOR + e.size;
        if (end > US_FORMATS_META_FAT32_MAX_FILE) {
            return US_E_PACK_MAGIC;
        }
    }
    f->index = index;
    return US_OK;
}

// Opens part `part` of `cls` (its earlier parts hold `first` assets) as the next file and validates it.
// US_E_IO_OPEN from a part after the first means the class has no such part: the file is not kept.
static us_err_t open_part(us_mem_arena_t *arena, const char *root, uint32_t cls, uint32_t part, uint32_t first) {
    char path[US_IO_PATH_BYTES];
    make_path(path, root, cls, part);
    pack_file_t *f = &s.file[s.files];
    us_err_t err = us_io_open(path, &f->io);
    if (err != US_OK) {
        return err;
    }
    us_pack_header_t h;
    err = read_header(f->io, cls, part, first, s.files != 0u, &h);
    if (err == US_OK && s.files == 0u) {
        for (uint32_t i = 0; i < sizeof s.package_id; i++) {
            s.package_id[i] = h.package_id[i];
        }
    }
    if (err == US_OK) {
        err = read_index(arena, f, &h);
    }
    if (err != US_OK) {
        return err;
    }
    f->cls = cls;
    f->part = part;
    f->first = first;
    f->count = h.asset_count;
    f->data_offset = h.data_offset;
    f->header_crc = h.header_crc32;
    s.files++;
    return US_OK;
}

us_err_t us_pack_init(us_mem_arena_t *arena, const char *root) {
    us_io_init(); // the package's first file IO is pack's (C-THR-3: file IO only from loader, pack at boot, diag)
    s.files = 0;
    for (uint32_t c = 0; c < CLASSES; c++) {
        s.cls[c] = (pack_class_t){.first = 0, .parts = 0, .count = 0};
    }
    us_err_t err = us_mem_arena_take_dma(arena, HEADER, &s.scratch);
    for (uint32_t c = 1; err == US_OK && c < CLASSES; c++) {
        pack_class_t *k = &s.cls[c];
        k->first = s.files;
        err = open_part(arena, root, c, 0, 0);
        // the next parts, while io's table keeps a file for each class still to open (resources.md
        // section 2: a class splits only above pack.part_max_bytes, so a few parts at most)
        while (err == US_OK) {
            k->count += s.file[s.files - 1u].count;
            k->parts++;
            if (s.files + (CLASSES - 1u - c) >= FILES) {
                break;
            }
            err = open_part(arena, root, c, k->parts, k->count);
            if (err == US_E_IO_OPEN) {
                err = US_OK;
                break;
            }
        }
    }
    return err;
}

uint32_t us_pack_count(uint32_t cls) {
    return cls < CLASSES ? s.cls[cls].count : 0u;
}

us_err_t us_pack_locate(uint32_t id, us_pack_asset_t *out) {
    *out = (us_pack_asset_t){.id = 0, .file = 0, .offset = 0, .size = 0, .meta = 0};
    const uint32_t cls = US_PACK_CLASS(id);
    const uint32_t index = US_PACK_INDEX(id);
    if (cls == 0u || cls >= CLASSES || index >= s.cls[cls].count) {
        return US_E_PACK_ASSET;
    }
    const pack_class_t *k = &s.cls[cls];
    uint32_t f = k->first;
    while (index >= s.file[f].first + s.file[f].count) {
        f++;
    }
    US_ASSERT(f < k->first + k->parts);
    us_pack_index_entry_t e;
    us_pack_index_entry_read(s.file[f].index + (uintptr_t)(index - s.file[f].first) * ENTRY, &e);
    *out = (us_pack_asset_t){
        .id = id, .file = f, .offset = s.file[f].data_offset + e.sector * SECTOR, .size = e.size, .meta = e.meta};
    return US_OK;
}

us_err_t us_pack_read(const us_pack_asset_t *a, uint32_t offset, const us_dma_buf_t *dst, uint32_t dst_offset,
                      uint32_t bytes) {
    US_ASSERT(a->file < s.files && offset <= a->size && bytes <= a->size - offset);
    return us_io_read(s.file[a->file].io, a->offset + offset, dst, dst_offset, bytes);
}

us_err_t us_pack_script_header(us_script_header_t *out) {
    const uint32_t bytes = (uint32_t)sizeof(us_script_header_t);
    us_pack_asset_t a;
    us_err_t err = us_pack_locate(US_PACK_ID(US_ASSET_CLASS_SCRIPT, 0u), &a);
    if (err == US_OK && a.size < bytes) {
        err = US_E_PACK_ASSET;
    }
    if (err == US_OK) {
        err = us_pack_read(&a, 0, &s.scratch, 0, bytes);
    }
    if (err == US_OK) {
        us_script_header_read(s.scratch.ptr, out);
    }
    return err;
}

us_err_t us_pack_recheck(void) {
    for (uint32_t i = 0; i < s.files; i++) {
        const pack_file_t *f = &s.file[i];
        us_pack_header_t h;
        const us_err_t err = read_header(f->io, f->cls, f->part, f->first, true, &h);
        if (err != US_OK) {
            return err;
        }
        if (h.asset_count != f->count || h.header_crc32 != f->header_crc) {
            return US_E_PACK_MAGIC;
        }
    }
    return US_OK;
}
