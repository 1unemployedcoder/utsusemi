// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// A save record's frame and its sections (save_int.h; spec/formats.toml save.*, ADR-0050, ADR-0017): the header of
// spec/formats.toml with its CRC32, then each registered section in a frame of its stable id, its owner's layout
// version and its length. A load reads every frame before any section (INV-SYS-8), lets every owner check its section
// before any owner applies one, and finds each section by id, so neither the order a build registers its sections in
// nor anything a build assigns reaches the record (INV-DATA-3).

#include <stddef.h>

#include "base/base.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_formats.h"
#include "save/save_int.h"

// The headers' bytes (spec/formats.toml save.*.sections header): magic u8[4], version u16, flags u16, crc32 u32,
// size u32, generation u32, and the game record's play_ms u64.
#define GAME_HEADER   28u
#define SYSTEM_HEADER 20u
// The CRC32 field, and the start of what it covers: the record after the field.
#define CRC_AT   8u
#define CRC_FROM 12u
// A section's frame (spec/formats.toml save.section_frame): id u32 (FNV-1a 32 of its name), version u16, pad u16
// (zero), bytes u32.
#define FRAME_BYTES 12u
// FNV-1a's 32-bit offset basis and prime.
#define FNV32_BASIS 2166136261u
#define FNV32_PRIME 16777619u

typedef struct reg_t {
    uint32_t id; // FNV-1a 32 of the section's name
    us_save_section_t sec;
} reg_t;

static struct {
    reg_t reg[2][US_SAVE_SECTIONS_MAX]; // per record, in registration order
    uint32_t count[2];
    uint16_t reading; // the layout version of the section an owner reads now (us_save_read_version)
} s;

static const uint8_t MAGIC[2][4] = {
    [US_SAVE_GAME] = {'U', 'S', 'S', 'V'},
    [US_SAVE_SYSTEM] = {'U', 'S', 'S', 'S'},
};

static uint32_t header_bytes(us_save_record_t record) {
    return record == US_SAVE_GAME ? GAME_HEADER : SYSTEM_HEADER;
}

static uint32_t room(us_save_record_t record) {
    static const uint32_t ROOM[2] = {[US_SAVE_GAME] = US_FORMATS_SAVE_GAME_MAX_SIZE,
                                     [US_SAVE_SYSTEM] = US_FORMATS_SAVE_SYSTEM_MAX_SIZE};
    return ROOM[record];
}

// A section's stable id: FNV-1a 32 of its spec/formats.toml name, which no build changes.
static uint32_t name_id(const char *name) {
    uint32_t h = FNV32_BASIS;
    for (const char *p = name; *p != '\0'; p++) {
        h = (h ^ (uint8_t)*p) * FNV32_PRIME;
    }
    return h;
}

void us_save_record_reset(void) {
    s.count[US_SAVE_GAME] = 0;
    s.count[US_SAVE_SYSTEM] = 0;
}

void us_save_register(us_save_record_t record, const us_save_section_t *section) {
    US_ASSERT(record == US_SAVE_GAME || record == US_SAVE_SYSTEM);
    US_ASSERT(section->name != NULL && section->name[0] != '\0');
    US_ASSERT(section->write != NULL && section->read != NULL);
    US_ASSERT(section->oldest <= section->version);
    US_ASSERT(s.count[record] < US_SAVE_SECTIONS_MAX);
    const uint32_t id = name_id(section->name);
    for (uint32_t i = 0; i < s.count[record]; i++) {
        US_ASSERT(s.reg[record][i].id != id); // a name twice, or two names of one id: neither could be found
    }
    s.reg[record][s.count[record]] = (reg_t){.id = id, .sec = *section};
    s.count[record]++;
}

us_err_t us_save_record_build(us_save_record_t record, uint8_t *buf, uint32_t *bytes) {
    const uint32_t head = header_bytes(record);
    us_serial_t w;
    us_serial_writer(&w, buf + head, room(record) - head);
    for (uint32_t i = 0; i < s.count[record] && us_serial_status(&w) == US_OK; i++) {
        const reg_t *g = &s.reg[record][i];
        const uint32_t frame = w.pos;
        us_serial_put_u32(&w, g->id);
        us_serial_put_u16(&w, g->sec.version);
        us_serial_put_u16(&w, 0u);
        us_serial_put_u32(&w, 0u); // the section's bytes, once its owner has written them
        const uint32_t from = w.pos;
        g->sec.write(&w, g->sec.ctx);
        if (us_serial_status(&w) == US_OK) {
            us_serial_t len;
            us_serial_writer(&len, buf + head + frame + 8u, 4u);
            us_serial_put_u32(&len, w.pos - from);
        }
    }
    const us_err_t err = us_serial_status(&w);
    *bytes = err == US_OK ? head + w.pos : 0u;
    return err;
}

void us_save_record_seal(us_save_record_t record, uint8_t *buf, uint32_t bytes, uint32_t gen, uint64_t play_ms) {
    const uint32_t head = header_bytes(record);
    US_ASSERT(bytes >= head && bytes <= room(record));
    us_serial_t h;
    us_serial_writer(&h, buf, head);
    us_serial_put_bytes(&h, MAGIC[record], 4u);
    us_serial_put_u16(&h, US_SAVE_FRAME_VERSION);
    us_serial_put_u16(&h, 0u); // flags: none is defined
    us_serial_put_u32(&h, 0u); // the CRC32, below
    us_serial_put_u32(&h, bytes);
    us_serial_put_u32(&h, gen);
    if (record == US_SAVE_GAME) {
        us_serial_put_u64(&h, play_ms);
    }
    const us_err_t err = us_serial_status(&h);
    US_ASSERT(err == US_OK && h.pos == head);
    us_serial_writer(&h, buf + CRC_AT, 4u);
    us_serial_put_u32(&h, us_base_crc32(0, buf + CRC_FROM, bytes - CRC_FROM));
}

us_err_t us_save_record_check(us_save_record_t record, const uint8_t *buf, uint32_t bytes, us_save_frame_t *out) {
    const uint32_t head = header_bytes(record);
    *out = (us_save_frame_t){.bytes = 0, .gen = 0, .play_ms = 0};
    if (bytes < head || bytes > room(record)) {
        return US_E_SAVE_CORRUPT;
    }
    us_serial_t r;
    us_serial_reader(&r, buf, head);
    uint8_t magic[4];
    us_serial_get_bytes(&r, magic, 4u);
    for (uint32_t i = 0; i < 4u; i++) {
        if (magic[i] != MAGIC[record][i]) {
            return US_E_SAVE_CORRUPT;
        }
    }
    // the version before anything it lays out: another one is a record this build cannot read (INV-SYS-8); each
    // refusal for another build's record names its check in diag (the version and the flags as the record holds them)
    const uint16_t version = us_serial_get_u16(&r);
    const uint16_t flags = us_serial_get_u16(&r);
    if (version != US_SAVE_FRAME_VERSION) {
        us_diag_log("save: record frame refused", US_E_SAVE_REVISION, (int32_t)((uint32_t)version << 16u | flags));
        return US_E_SAVE_REVISION;
    }
    const uint32_t crc = us_serial_get_u32(&r);
    // each record says its own length: the utility may deliver more than was written, or report its buffer's room
    // (ruling LR-16)
    const uint32_t size = us_serial_get_u32(&r);
    const uint32_t gen = us_serial_get_u32(&r);
    const uint64_t play_ms = record == US_SAVE_GAME ? us_serial_get_u64(&r) : 0u;
    if (size < head || size > bytes || us_base_crc32(0, buf + CRC_FROM, size - CRC_FROM) != crc) {
        return US_E_SAVE_CORRUPT;
    }
    if (flags != 0u) {
        us_diag_log("save: record frame refused", US_E_SAVE_REVISION, (int32_t)((uint32_t)version << 16u | flags));
        return US_E_SAVE_REVISION;
    }
    *out = (us_save_frame_t){.bytes = size, .gen = gen, .play_ms = play_ms};
    return US_OK;
}

bool us_save_record_find(const uint8_t *buf, uint32_t bytes, const char *name, us_serial_t *r, uint16_t *version) {
    const uint32_t id = name_id(name);
    uint32_t pos = header_bytes(US_SAVE_GAME);
    while (pos <= bytes && bytes - pos >= FRAME_BYTES) {
        us_serial_t f;
        us_serial_reader(&f, buf + pos, FRAME_BYTES);
        const uint32_t at = us_serial_get_u32(&f);
        const uint16_t v = us_serial_get_u16(&f);
        (void)us_serial_get_u16(&f);
        const uint32_t len = us_serial_get_u32(&f);
        pos += FRAME_BYTES;
        if (len > bytes - pos) {
            return false;
        }
        if (at == id) {
            us_serial_reader(r, buf + pos, len);
            *version = v;
            return true;
        }
        pos += len;
    }
    return false;
}

// Whether `sec`'s owner reads layout `version`: its own, or one from its `oldest` on (a migration).
static bool takes(const us_save_section_t *sec, uint16_t version) {
    return version == sec->version || (sec->oldest != 0u && version >= sec->oldest && version < sec->version);
}

// Reads every section frame of the `bytes`-byte record (whose frame passed) into `w`, before any section is read.
static us_err_t find_sections(us_save_record_t record, const uint8_t *buf, uint32_t bytes, us_save_sections_t *w) {
    bool found[US_SAVE_SECTIONS_MAX] = {false};
    uint32_t pos = header_bytes(record);
    while (pos < bytes) {
        if (bytes - pos < FRAME_BYTES) {
            return US_E_SAVE_CORRUPT;
        }
        us_serial_t f;
        us_serial_reader(&f, buf + pos, FRAME_BYTES);
        const uint32_t id = us_serial_get_u32(&f);
        const uint16_t version = us_serial_get_u16(&f);
        const uint16_t pad = us_serial_get_u16(&f);
        const uint32_t len = us_serial_get_u32(&f);
        pos += FRAME_BYTES;
        if (pad != 0u || len > bytes - pos) {
            return US_E_SAVE_CORRUPT;
        }
        uint32_t i = 0;
        while (i < s.count[record] && s.reg[record][i].id != id) {
            i++;
        }
        if (i == s.count[record] || !takes(&s.reg[record][i].sec, version)) {
            // a section this build does not know, or of a layout its owner does not read: its id, then that layout
            us_diag_log("save: section refused", US_E_SAVE_REVISION, (int32_t)id);
            us_diag_log("save: section layout", US_E_SAVE_REVISION, (int32_t)version);
            return US_E_SAVE_REVISION;
        }
        if (found[i]) {
            return US_E_SAVE_CORRUPT;
        }
        found[i] = true;
        w->at[i] = pos;
        w->len[i] = len;
        w->version[i] = version;
        pos += len;
    }
    for (uint32_t i = 0; i < s.count[record]; i++) {
        if (!found[i] && !s.reg[record][i].sec.optional) {
            us_diag_log("save: section missing", US_E_SAVE_REVISION, (int32_t)s.reg[record][i].id);
            return US_E_SAVE_REVISION; // written by a build that did not have this section
        }
        if (!found[i]) { // an optional one: its owner reads no bytes, of layout 0 (us_save_read_version)
            w->at[i] = 0;
            w->len[i] = 0;
            w->version[i] = 0;
        }
    }
    return US_OK;
}

// Runs every owner's read over its section, checking (`apply` false) or restoring.
static us_err_t read_sections(const us_save_sections_t *w, bool apply) {
    for (uint32_t i = 0; i < s.count[w->record]; i++) {
        const reg_t *g = &s.reg[w->record][i];
        us_serial_t r;
        us_serial_reader(&r, w->buf + w->at[i], w->len[i]);
        s.reading = w->version[i];
        us_err_t err = g->sec.read(&r, apply, g->sec.ctx);
        US_ASSERT(err == US_OK || err == US_E_SAVE_REVISION || err == US_E_SAVE_CORRUPT);
        if (err == US_OK && (us_serial_status(&r) != US_OK || r.pos != r.size)) {
            err = US_E_SAVE_CORRUPT; // the section's bytes are not what its version says they are
        }
        if (err != US_OK) {
            US_ASSERT(!apply); // the check pass read the same bytes and passed: nothing may fail half applied
            us_diag_log("save: section check refused", err, (int32_t)g->id); // its owner's check (a key, a value)
            return err;
        }
    }
    return US_OK;
}

us_err_t us_save_record_sections(us_save_record_t record, const uint8_t *buf, uint32_t bytes, us_save_sections_t *out) {
    *out = (us_save_sections_t){.buf = buf, .record = record};
    const us_err_t err = find_sections(record, buf, bytes, out);
    return err == US_OK ? read_sections(out, false) : err;
}

void us_save_record_apply(const us_save_sections_t *w) {
    const us_err_t err = read_sections(w, true);
    US_ASSERT(err == US_OK);
}

uint16_t us_save_read_version(void) {
    return s.reading;
}

bool us_save_section(const us_save_sections_t *w, const char *name, us_serial_t *r) {
    const uint32_t id = name_id(name);
    for (uint32_t i = 0; i < s.count[w->record]; i++) {
        if (s.reg[w->record][i].id == id) {
            us_serial_reader(r, w->buf + w->at[i], w->len[i]);
            return true;
        }
    }
    return false;
}
