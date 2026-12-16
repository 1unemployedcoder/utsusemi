// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The link probe (ADR-0089): built with tools/psp.mk, the engine's flags and pthread-free link, it
// uses newlib from the main thread (formatting, string functions, stdio to a file on the Memory
// Stick) and writes linkprobe.txt next to its EBOOT, one key=value per line, ending with
// probe.done=1. tools/check.sh runs it in PPSSPPHeadless and checks every line.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <pspkernel.h>

PSP_MODULE_INFO("linkprobe", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_HEAP_SIZE_KB(64);

enum { PATH_MAX_LEN = 256, LINE_MAX_LEN = 128, OUT_MAX_LEN = 1024 };

static char s_out[OUT_MAX_LEN];
static size_t s_used;

static void put(const char *key, const char *value) {
    int n = snprintf(s_out + s_used, sizeof s_out - s_used, "%s=%s\n", key, value);
    if (n > 0 && (size_t)n < sizeof s_out - s_used) {
        s_used += (size_t)n;
    }
}

static const char *verdict(int ok) {
    return ok ? "pass" : "fail";
}

static int check_format(void) {
    char buf[LINE_MAX_LEN];
    long long big = 1LL << 40;
    int n = snprintf(buf, sizeof buf, "%d|%u|%x|%08X|%s|%5.2s|%lld|%c|%%", -42, 42u, 0x2au, 0xbeefu, "probe", "abc",
                     big, 'z');
    return n > 0 && strcmp(buf, "-42|42|2a|0000BEEF|probe|   ab|1099511627776|z|%") == 0;
}

static int check_strings(void) {
    char a[16];
    char b[16];
    memset(a, 'x', sizeof a);
    strncpy(a, "utsusemi", sizeof a);
    memcpy(b, a, sizeof b);
    char *end = NULL;
    long v = strtol("-0x1F", &end, 16);
    unsigned long u = strtoul("4294967295", NULL, 10);
    return strlen(a) == 8 && memcmp(a, b, sizeof a) == 0 && strchr(a, 's') == a + 2 && strrchr(a, 's') == a + 4 &&
           strcmp(a, "utsusemj") < 0 && strncmp(a, "utsuX", 4) == 0 && v == -31 && end != NULL && *end == '\0' &&
           u == 4294967295ul && strstr(a, "seM") == NULL && strstr(a, "sem") == a + 4;
}

static int check_stdio(const char *dir) {
    char path[PATH_MAX_LEN];
    char line[LINE_MAX_LEN];
    int ok = snprintf(path, sizeof path, "%s/linkprobe.tmp", dir) > 0;
    FILE *f = ok ? fopen(path, "w") : NULL;
    if (f == NULL) {
        return 0;
    }
    ok = fprintf(f, "line %d of %s\n", 1, "probe") > 0 && fputs("second\n", f) >= 0;
    ok = (fclose(f) == 0) && ok;
    f = fopen(path, "r");
    if (f == NULL) {
        return 0;
    }
    ok = ok && fgets(line, sizeof line, f) != NULL && strcmp(line, "line 1 of probe\n") == 0;
    ok = ok && fgets(line, sizeof line, f) != NULL && strcmp(line, "second\n") == 0;
    ok = ok && fseek(f, 0, SEEK_END) == 0 && ftell(f) == 23;
    ok = (fclose(f) == 0) && ok;
    return (remove(path) == 0) && ok;
}

int main(int argc, char *argv[]) {
    char dir[PATH_MAX_LEN];
    char path[PATH_MAX_LEN];
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    size_t len = slash != NULL ? (size_t)(slash - self) : 0;
    if (len == 0 || len >= sizeof dir) {
        sceKernelExitGame();
        return 1;
    }
    memcpy(dir, self, len);
    dir[len] = '\0';

    put("probe.format", "utsusemi-linkprobe/1");
    put("probe.format_functions", verdict(check_format()));
    put("probe.string_functions", verdict(check_strings()));
    put("probe.stdio_file", verdict(check_stdio(dir)));
    put("probe.done", "1");

    int ok = snprintf(path, sizeof path, "%s/linkprobe.txt", dir) > 0;
    FILE *f = ok ? fopen(path, "w") : NULL;
    if (f != NULL) {
        (void)fwrite(s_out, 1, s_used, f);
        (void)fclose(f);
    }
    sceKernelExitGame();
    return 0;
}
