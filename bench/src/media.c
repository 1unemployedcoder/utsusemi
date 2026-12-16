// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
#include "media.h"

#include <malloc.h>
#include <stdio.h>
#include <string.h>

#include <pspiofilemgr.h>

#include "bench.h"

void media_path(char *out, size_t n, const char *name) {
    snprintf(out, n, "%smedia/%s", g_env.dir, name);
}

int media_load(const char *name, Blob *b) {
    char path[320];
    media_path(path, sizeof(path), name);
    b->data = NULL;
    b->size = 0;
    const SceUID fd = sceIoOpen(path, PSP_O_RDONLY, 0);
    if (fd < 0) {
        return fd;
    }
    const SceOff size = sceIoLseek(fd, 0, PSP_SEEK_END);
    sceIoLseek(fd, 0, PSP_SEEK_SET);
    if (size <= 0 || size > 64 * 1024 * 1024) {
        sceIoClose(fd);
        return -1;
    }
    b->data = (uint8_t *)memalign(64, (size_t)size + 64);
    if (!b->data) {
        sceIoClose(fd);
        return -1;
    }
    size_t got = 0;
    while (got < (size_t)size) {
        const int r =
            sceIoRead(fd, b->data + got, (SceSize)((size_t)size - got > 1048576 ? 1048576 : (size_t)size - got));
        if (r <= 0) {
            sceIoClose(fd);
            media_free(b);
            return r < 0 ? r : -1;
        }
        got += (size_t)r;
        exit_checkpoint();
    }
    sceIoClose(fd);
    b->data[size] = 0;
    b->size = (size_t)size;
    return 0;
}

void media_free(Blob *b) {
    free(b->data);
    b->data = NULL;
    b->size = 0;
}

static Params g_params;
static Blob g_params_blob;
static int g_params_state; // 0 not loaded, 1 ok, -1 failed

const Params *media_params(void) {
    if (g_params_state == 0) {
        char saved[96];
        res_prefix_save(saved, sizeof(saved));
        res_prefix("media.");
        const int rc = media_load("params.txt", &g_params_blob);
        res_hex("params_rc", (uint32_t)rc);
        g_params_state = -1;
        if (rc == 0) {
            const int n = params_parse(&g_params, (char *)g_params_blob.data);
            res_int("params_entries", n);
            const char *fmt = params_str(&g_params, "format");
            res_str("format", fmt ? fmt : "missing");
            if (n > 0 && fmt && strcmp(fmt, "subahibi-media/1") == 0) {
                g_params_state = 1;
            } else {
                res_str("error", "media/params.txt is not subahibi-media/1");
            }
        } else {
            res_str("error", "media/params.txt missing: deploy with make deploy");
        }
        res_flush();
        res_prefix("%s", saved);
    }
    return g_params_state == 1 ? &g_params : NULL;
}

int media_load_param(const Params *p, const char *key, Blob *b) {
    const char *name = params_str(p, key);
    if (!name) {
        res_str(key, "missing in params.txt");
        return -1;
    }
    const int rc = media_load(name, b);
    if (rc != 0) {
        char k[96];
        snprintf(k, sizeof(k), "%s.load_rc", key);
        res_hex(k, (uint32_t)rc);
    }
    return rc;
}
