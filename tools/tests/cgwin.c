/* Test-only: report the WindowServer's view of a process's windows.
 *
 *   cc -O2 -o cgwin cgwin.c -framework CoreGraphics -framework CoreFoundation
 *   ./cgwin <pid>            # every window the WindowServer knows for <pid>
 *   ./cgwin --all            # every window, one JSON object per line
 *
 * The point is to check a test game's invisibility without looking at the
 * screen: CGWindowListCopyWindowInfo reports the WindowServer's own on-screen
 * flag, layer and alpha, which is what Mission Control, the Dock and Cmd-Tab
 * consult. Output is JSON Lines so the Python harness can parse it.
 *
 * "spaces" counts the Spaces a window is on. It is 0 for a window that was never
 * shown, while the on-screen flag is also false for a window on a Space that is not
 * the current one. It is -1 when macOS cannot say.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <CoreGraphics/CoreGraphics.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void emit_string(const char *key, CFStringRef value, int first) {
    char buffer[512] = {0};
    if (value) {
        CFStringGetCString(value, buffer, sizeof(buffer), kCFStringEncodingUTF8);
    }
    printf("%s\"%s\":\"", first ? "" : ",", key);
    for (const char *p = buffer; *p; p++) {
        if (*p == '"' || *p == '\\') putchar('\\');
        if ((unsigned char)*p < 0x20) { printf("\\u%04x", (unsigned char)*p); continue; }
        putchar(*p);
    }
    printf("\"");
}

static int number_from(CFDictionaryRef dict, CFStringRef key, double *out) {
    CFNumberRef number = CFDictionaryGetValue(dict, key);
    if (!number || CFGetTypeID(number) != CFNumberGetTypeID()) return 0;
    return CFNumberGetValue(number, kCFNumberDoubleType, out);
}

static int count_spaces(CFNumberRef window) {
    int (*connection)(void) = dlsym(RTLD_DEFAULT, "CGSMainConnectionID");
    CFArrayRef (*copy_spaces)(int, int, CFArrayRef) = dlsym(RTLD_DEFAULT, "CGSCopySpacesForWindows");
    if (!connection || !copy_spaces || !window) return -1;
    CFArrayRef windows = CFArrayCreate(NULL, (const void **)&window, 1, &kCFTypeArrayCallBacks);
    CFArrayRef spaces = copy_spaces(connection(), 7 /* every kind */, windows);
    int count = spaces ? (int)CFArrayGetCount(spaces) : -1;
    if (spaces) CFRelease(spaces);
    CFRelease(windows);
    return count;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s <pid>|--all\n", argv[0]);
        return 2;
    }
    pid_t wanted = 0;
    if (strcmp(argv[1], "--all") != 0) wanted = (pid_t)atoi(argv[1]);

    /* A window is only seen if it overlaps a display; kCGWindowIsOnscreen means
       "not ordered out", so it is true even for a window parked off every
       display. Compute the real intersection with the active displays. */
    CGDirectDisplayID displays[16];
    uint32_t display_count = 0;
    CGRect display_bounds[16];
    if (CGGetActiveDisplayList(16, displays, &display_count) == kCGErrorSuccess) {
        for (uint32_t i = 0; i < display_count && i < 16; i++) {
            display_bounds[i] = CGDisplayBounds(displays[i]);
        }
    }

    /* kCGWindowIsOnscreen is only filled in for the on-screen query, so ask
       both and mark membership of the on-screen list. */
    CFArrayRef onscreen = CGWindowListCopyWindowInfo(
        kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID);
    CFArrayRef all = CGWindowListCopyWindowInfo(kCGWindowListOptionAll, kCGNullWindowID);
    if (!all) {
        fprintf(stderr, "CGWindowListCopyWindowInfo failed (no WindowServer access?)\n");
        return 1;
    }

    CFMutableSetRef onscreen_ids = CFSetCreateMutable(NULL, 0, NULL);
    if (onscreen) {
        for (CFIndex i = 0; i < CFArrayGetCount(onscreen); i++) {
            CFDictionaryRef w = CFArrayGetValueAtIndex(onscreen, i);
            CFNumberRef number = CFDictionaryGetValue(w, kCGWindowNumber);
            if (number) CFSetAddValue(onscreen_ids, number);
        }
    }

    for (CFIndex i = 0; i < CFArrayGetCount(all); i++) {
        CFDictionaryRef w = CFArrayGetValueAtIndex(all, i);
        double pid_value = 0, layer = 0, alpha = 1;
        number_from(w, kCGWindowOwnerPID, &pid_value);
        if (wanted && (pid_t)pid_value != wanted) continue;
        number_from(w, kCGWindowLayer, &layer);
        number_from(w, kCGWindowAlpha, &alpha);
        CFNumberRef number = CFDictionaryGetValue(w, kCGWindowNumber);
        int is_onscreen = number && CFSetContainsValue(onscreen_ids, number);

        printf("{");
        emit_string("owner", CFDictionaryGetValue(w, kCGWindowOwnerName), 1);
        printf(",\"pid\":%d", (int)pid_value);
        if (number) {
            int window_id = 0;
            CFNumberGetValue(number, kCFNumberIntType, &window_id);
            printf(",\"id\":%d", window_id);
        }
        printf(",\"layer\":%d,\"alpha\":%.4f,\"onscreen\":%s", (int)layer, alpha,
               is_onscreen ? "true" : "false");
        printf(",\"spaces\":%d", count_spaces(number));
        CGRect bounds = CGRectZero;
        CFDictionaryRef bounds_dict = CFDictionaryGetValue(w, kCGWindowBounds);
        double visible_area = 0;
        if (bounds_dict && CGRectMakeWithDictionaryRepresentation(bounds_dict, &bounds)) {
            printf(",\"x\":%.1f,\"y\":%.1f,\"w\":%.1f,\"h\":%.1f",
                   bounds.origin.x, bounds.origin.y, bounds.size.width, bounds.size.height);
            for (uint32_t d = 0; d < display_count && d < 16; d++) {
                CGRect overlap = CGRectIntersection(bounds, display_bounds[d]);
                if (!CGRectIsNull(overlap)) {
                    visible_area += (double)overlap.size.width * (double)overlap.size.height;
                }
            }
        }
        printf(",\"visible_area\":%.1f,\"on_display\":%s", visible_area,
               visible_area > 0 ? "true" : "false");
        emit_string("name", CFDictionaryGetValue(w, kCGWindowName), 0);
        printf("}\n");
    }

    if (onscreen_ids) CFRelease(onscreen_ids);
    if (onscreen) CFRelease(onscreen);
    CFRelease(all);
    return 0;
}
