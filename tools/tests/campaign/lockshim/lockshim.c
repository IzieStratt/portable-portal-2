/*
 * Test-only single-instance lock redirect for campaign scenario runs.
 *
 * The engine launcher (launcher/launcher.cpp GrabSourceMutex) enforces one
 * instance per machine by flocking /tmp/source_engine_<CRC32(-game)>.lock.
 * Campaign runs launch `portal2_osx` directly with the unmodified
 * `-game portal2` argument, so that lock would serialize every run.
 * This shim, injected with DYLD_INSERT_LIBRARIES, redirects only opens of
 * files whose basename starts with "source_engine_" into the per-run
 * directory named by PORTAL2_TEST_LOCKDIR. Every other open passes through
 * untouched. The engine still sees the canonical game directory, so
 * COM_GetModDirectory() and the filesystem search paths are identical to a
 * normal launch; nothing in the game is patched.
 *
 * fishhook (Facebook, BSD) is vendored alongside this file. It rebinds the
 * lazy/non-lazy symbol pointers in each image, which is required because
 * dyld binds "_open"/"_openat" directly to libSystem for this binary
 * (plain symbol interposition does not take effect).
 *
 * Failure mode: if PORTAL2_TEST_LOCKDIR is unset or rebinding fails, opens
 * are left alone and the engine's own lock applies (fail closed: concurrent
 * runs serialize or exit instead of silently sharing state).
 */
#define _DARWIN_C_SOURCE 1
#include <dlfcn.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "fishhook.h"

static char shim_dir_g[4096];
static int (*real_openat_fn)(int, const char *, int, ...) = NULL;
static int (*real_open_fn)(const char *, int, ...) = NULL;
static void *orig_openat_slot = NULL;
static void *orig_open_slot = NULL;

static bool rewrite_path(const char *path, char *buf, size_t n) {
    if (!shim_dir_g[0] || !path) return false;
    const char *base = strrchr(path, '/');
    base = base ? base + 1 : path;
    if (strncmp(base, "source_engine_", 14) != 0) return false;
    snprintf(buf, n, "%s/%s", shim_dir_g, base);
    return true;
}

static int shim_openat(int dirfd, const char *path, int flags, ...) {
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    char buf[8192];
    const char *use = path;
    if (rewrite_path(path, buf, sizeof(buf))) use = buf;
    return real_openat_fn(dirfd, use, flags, mode);
}

static int shim_open(const char *path, int flags, ...) {
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    char buf[8192];
    const char *use = path;
    if (rewrite_path(path, buf, sizeof(buf))) use = buf;
    return real_open_fn(use, flags, mode);
}

__attribute__((constructor)) static void init_lockshim(void) {
    const char *dir = getenv("PORTAL2_TEST_LOCKDIR");
    if (dir && dir[0]) snprintf(shim_dir_g, sizeof(shim_dir_g), "%s", dir);
    real_openat_fn = (int (*)(int, const char *, int, ...))dlsym(RTLD_NEXT, "openat");
    real_open_fn = (int (*)(const char *, int, ...))dlsym(RTLD_NEXT, "open");
    if (!real_openat_fn || !real_open_fn || !shim_dir_g[0]) return;
    /* fishhook matches names without the leading Mach-O underscore. */
    struct rebinding rebs[2] = {
        {"openat", (void *)shim_openat, &orig_openat_slot},
        {"open", (void *)shim_open, &orig_open_slot},
    };
    (void)rebind_symbols(rebs, 2);
    if (orig_openat_slot) real_openat_fn = (int (*)(int, const char *, int, ...))orig_openat_slot;
    if (orig_open_slot) real_open_fn = (int (*)(const char *, int, ...))orig_open_slot;
}

/*
 * Test-only alert suppression for hidden campaign runs.
 *
 * The launcher's logging listener (launcher/launcher.cpp) raises a modal
 * CFUserNotificationDisplayAlert dialog for fatal/warning conditions. A
 * hidden background test game that hits one would block forever on a dialog
 * nobody can dismiss. Interactive launches must still show dialogs, so this
 * lives here in the harness shim (injected only by run.py) rather than in
 * game code: when PORTAL2_TEST_NO_ALERTS=1 is set, the alert call becomes a
 * no-op that reports success. The message still reached stderr via the
 * launcher's unconditional fprintf, and the per-run stderr log captures it.
 * fishhook rebinding is required for the same reason as open/openat above:
 * dyld binds the CoreFoundation import directly.
 */
static int32_t (*real_alert_fn)(double, unsigned long long, const void *, const void *,
                                const void *, const void *, const void *, const void *,
                                const void *, const void *, unsigned long long *) = NULL;
static void *orig_alert_slot = NULL;
static bool no_alerts_g = false;

static int32_t shim_display_alert(double timeout, unsigned long long flags,
                                  const void *icon_url, const void *sound_url,
                                  const void *localization_url, const void *alert_header,
                                  const void *alert_message, const void *default_title,
                                  const void *alternate_title, const void *other_title,
                                  unsigned long long *response_flags) {
    if (no_alerts_g) {
        if (response_flags) *response_flags = 1; /* kCFUserNotificationDefaultResponse */
        return 0; /* noErr */
    }
    if (real_alert_fn) {
        return real_alert_fn(timeout, flags, icon_url, sound_url, localization_url,
                             alert_header, alert_message, default_title,
                             alternate_title, other_title, response_flags);
    }
    return 0;
}

__attribute__((constructor)) static void init_alertshim(void) {
    const char *no_alerts = getenv("PORTAL2_TEST_NO_ALERTS");
    if (!no_alerts || !no_alerts[0] || no_alerts[0] == '0') return;
    no_alerts_g = true;
    real_alert_fn = (int32_t (*)(double, unsigned long long, const void *, const void *,
                                 const void *, const void *, const void *, const void *,
                                 const void *, const void *, unsigned long long *))
        dlsym(RTLD_NEXT, "CFUserNotificationDisplayAlert");
    struct rebinding rebs[1] = {
        {"CFUserNotificationDisplayAlert", (void *)shim_display_alert, &orig_alert_slot},
    };
    (void)rebind_symbols(rebs, 1);
    if (orig_alert_slot) {
        real_alert_fn = (int32_t (*)(double, unsigned long long, const void *, const void *,
                                     const void *, const void *, const void *, const void *,
                                     const void *, const void *, unsigned long long *))
            orig_alert_slot;
    }
}
