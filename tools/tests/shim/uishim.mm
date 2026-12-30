// Test-only: drive the game's VGUI from the harness, without pixel clicks.
//
// DYLD-injected into portal2_osx by tools/tests/campaign/run.py when
// PORTAL2_TEST_UI_SOCK is set. Nothing here is part of the game: it resolves
// the engine's own interfaces with CreateInterface from the loaded modules
// (vgui2.dylib: IPanel/IVGui/IInputInternal, vguimatsurface.dylib: ISurface,
// client.dylib: IGameUI) and drives panels through them.
//
// Requests arrive on a Unix socket from the Python side (Game.ui) and are
// executed on the main thread, because VGUI is not thread safe: the socket
// thread queues a request and the AppKit event pump hook drains it once per
// frame, which is the same thread that runs VGUI.
//
// Protocol: one tab-separated request per line, one JSON object per reply.
//   ping
//   tree <maxdepth>
//   find <selector>
//   text <selector>
//   info <selector>
//   click <selector>              press+release the panel itself (no coordinates)
//   clickmouse <selector>         move the VGUI cursor to the panel centre, then press
//   command <selector> <command>  post a "Command" message, as a button's parent gets
//   gameui <activate|hide|visible>
//   key <pressed|released|typed> <keycode>
//   press <macOS keycode> [flags] [text]
//                                 press+release a key through AppKit and SDL, with NSEvent modifier flags held.
//                                 text is what it types
//   mouse <move|down|up|wheel> <x> <y> [n]
//                                 what the game hears from SDL, in pixels from the window's top left.
//                                 n is the button (0 left, 1 right) or the wheel's steps. the real cursor stays put
//   resizable                     whether a person could drag the window's edges
//   focus
// A selector is "name=NAME" (default), "class=CLASS", "path=A/B/C" from a root
// panel, or "id=VPANEL". Names are matched exactly first, then as a prefix.
//
// Environment: PORTAL2_TEST_UI_SOCK (required), PORTAL2_TEST_UI_LOG (optional).
#import <AppKit/AppKit.h>
#import <Foundation/Foundation.h>
#import <objc/runtime.h>

#include <ctype.h>
#include <dlfcn.h>
#include <errno.h>
#include <mach-o/dyld.h>
#include <mach-o/getsect.h>
#include <mach/mach.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#include <SDL2/SDL.h>

#include <string>
#include <vector>

#include "uishim_vgui.h"

// ------------------------------------------------------- main-thread marshalling

pthread_mutex_t g_mutex = PTHREAD_MUTEX_INITIALIZER;
pthread_cond_t g_request_ready = PTHREAD_COND_INITIALIZER;
pthread_cond_t g_request_done = PTHREAD_COND_INITIALIZER;
std::string g_request;
std::string g_response;
bool g_has_request = false;
bool g_done = false;
long g_drains = 0;

static NSEvent *key_event(NSEventType type, unsigned short code, unsigned long flags, NSString *text = @"") {
    return [NSEvent keyEventWithType:type
                            location:NSZeroPoint
                       modifierFlags:flags
                           timestamp:[[NSProcessInfo processInfo] systemUptime]
                        windowNumber:[[[NSApp windows] firstObject] windowNumber]
                             context:nil
                          characters:text
         charactersIgnoringModifiers:text
                           isARepeat:NO
                             keyCode:code];
}

static std::string press_key(unsigned short code, unsigned long flags, const char *text) {
    const unsigned short control = 59;
    if (flags) [NSApp postEvent:key_event(NSEventTypeFlagsChanged, control, flags) atStart:NO];
    [NSApp postEvent:key_event(NSEventTypeKeyDown, code, flags, @(text)) atStart:NO];
    if (!flags) {
        [NSApp postEvent:key_event(NSEventTypeKeyUp, code, 0) atStart:NO];
        return "{\"ok\":true}";
    }
    // VGUI handles a typed key after the frame's input, so control has to stay down for more than a frame
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC / 5), dispatch_get_main_queue(), ^{
        [NSApp postEvent:key_event(NSEventTypeKeyUp, code, flags) atStart:NO];
        [NSApp postEvent:key_event(NSEventTypeFlagsChanged, control, 0) atStart:NO];
    });
    return "{\"ok\":true}";
}

// SDL drops AppKit's mouse events while the real cursor is outside the hidden window, so the test's mouse replaces
// SDL's in the game's calls, and the real cursor never moves.
static void *sdl2(const char *name) {
    static void *library;
    for (uint32_t i = 0; !library && i < _dyld_image_count(); i++) {
        const char *path = _dyld_get_image_name(i);
        if (strstr(path, "/libSDL2-")) library = dlopen(path, RTLD_LAZY | RTLD_NOLOAD);
    }
    return library ? dlsym(library, name) : nullptr;
}

static int push_event(SDL_Event *event) { return ((int (*)(SDL_Event *))sdl2("SDL_PushEvent"))(event); }

static int g_mouse_x, g_mouse_y;
static Uint32 g_mouse_buttons;

static Uint32 get_mouse_state(int *x, int *y) {
    if (x) *x = g_mouse_x;
    if (y) *y = g_mouse_y;
    return g_mouse_buttons;
}

static void push_motion(int x, int y) {
    SDL_Event event = {};
    event.motion = {SDL_MOUSEMOTION, 0, 0, 0, g_mouse_buttons, x, y, x - g_mouse_x, y - g_mouse_y};
    g_mouse_x = x;
    g_mouse_y = y;
    push_event(&event);
}

static void warp_mouse(SDL_Window *, int x, int y) { push_motion(x, y); }

static bool replace_import(const char *name, void *replacement) {
    void *original = sdl2(name);
    bool replaced = false;
    for (uint32_t i = 0; original && i < _dyld_image_count(); i++) {
        if (!strstr(_dyld_get_image_name(i), "/launcher.dylib")) continue;
        unsigned long size = 0;
        void **slot = (void **)getsectiondata((const mach_header_64 *)_dyld_get_image_header(i), "__DATA_CONST", "__got", &size);
        for (void **end = slot + size / sizeof(void *); slot < end; slot++) {
            if (*slot != original) continue;
            vm_address_t page = trunc_page((vm_address_t)slot);
            vm_protect(mach_task_self(), page, vm_page_size, false, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY);
            *slot = replacement;
            vm_protect(mach_task_self(), page, vm_page_size, false, VM_PROT_READ);
            replaced = true;
        }
    }
    return replaced;
}

static std::string mouse(const char *arguments) {
    char kind[8];
    double x, y;
    int n = 0;
    if (sscanf(arguments, "%7s %lf %lf %d", kind, &x, &y, &n) < 3) return "{\"ok\":false,\"error\":\"bad mouse request\"}";
    static bool replaced = replace_import("SDL_GetMouseState", (void *)get_mouse_state) &&
                           replace_import("SDL_WarpMouseInWindow", (void *)warp_mouse);
    if (!replaced) return "{\"ok\":false,\"error\":\"launcher.dylib does not import SDL's mouse\"}";
    CGFloat scale = [[[NSApp windows] firstObject] backingScaleFactor];
    if (kind[0] == 'm') {
        push_motion((int)(x / scale), (int)(y / scale));
        return "{\"ok\":true}";
    }
    SDL_Event event = {};
    if (kind[0] == 'w') {
        event.wheel.type = SDL_MOUSEWHEEL;
        event.wheel.y = n;
    } else {
        bool down = kind[0] == 'd';
        Uint8 button = n ? SDL_BUTTON_RIGHT : SDL_BUTTON_LEFT;
        g_mouse_buttons = down ? g_mouse_buttons | SDL_BUTTON(button) : g_mouse_buttons & ~SDL_BUTTON(button);
        event.button = {down ? (Uint32)SDL_MOUSEBUTTONDOWN : (Uint32)SDL_MOUSEBUTTONUP, 0, 0, 0, button, (Uint8)(down ? SDL_PRESSED : SDL_RELEASED), 1, 0, g_mouse_x, g_mouse_y};
        event.button.timestamp = ((Uint32(*)())sdl2("SDL_GetTicks"))();
    }
    push_event(&event);
    return "{\"ok\":true}";
}

/* Runs on the main thread from the AppKit event pump: the same thread that
   runs VGUI. Every socket request waits here. */
void drain_requests() {
    pthread_mutex_lock(&g_mutex);
    while (g_has_request && !g_done) {
        if (g_request.rfind("press\t", 0) == 0) {
            char *flags;
            unsigned short code = (unsigned short)strtoul(g_request.c_str() + 6, &flags, 10);
            unsigned long held = strtoul(flags, &flags, 10);
            g_response = press_key(code, held, *flags ? flags + 1 : "");
        } else if (g_request.rfind("mouse\t", 0) == 0) {
            g_response = mouse(g_request.c_str() + 6);
        } else if (g_request == "resizable") {
            g_response = [[[NSApp windows] firstObject] styleMask] & NSWindowStyleMaskResizable
                             ? "{\"ok\":true,\"resizable\":true}" : "{\"ok\":true,\"resizable\":false}";
        } else {
            g_response = uishim_handle(g_request);
        }
        g_done = true;
        g_drains++;
        pthread_cond_broadcast(&g_request_done);
    }
    pthread_mutex_unlock(&g_mutex);
}

// ------------------------------------------------------------------ socket server

void *server_thread(void *argument) {
    const char *path = (const char *)argument;
    int listener = socket(AF_UNIX, SOCK_STREAM, 0);
    if (listener < 0) {
        fprintf(stderr, "[uishim] socket() failed\n");
        return nullptr;
    }
    struct sockaddr_un address;
    memset(&address, 0, sizeof(address));
    address.sun_family = AF_UNIX;
    snprintf(address.sun_path, sizeof(address.sun_path), "%s", path);
    unlink(path);
    if (bind(listener, (struct sockaddr *)&address, sizeof(address)) != 0) {
        fprintf(stderr, "[uishim] bind(%s) failed: %s\n", path, strerror(errno));
        close(listener);
        return nullptr;
    }
    if (listen(listener, 8) != 0) {
        fprintf(stderr, "[uishim] listen failed\n");
        close(listener);
        return nullptr;
    }
    fprintf(stderr, "[uishim] listening on %s\n", path);
    while (true) {
        int connection = accept(listener, nullptr, nullptr);
        if (connection < 0) continue;
        std::string pending;
        char buffer[4096];
        while (true) {
            ssize_t got = read(connection, buffer, sizeof(buffer));
            if (got <= 0) break;
            pending.append(buffer, (size_t)got);
            size_t newline;
            while ((newline = pending.find('\n')) != std::string::npos) {
                std::string line = pending.substr(0, newline);
                pending.erase(0, newline + 1);
                if (!line.empty() && line.back() == '\r') line.pop_back();
                std::string response;
                pthread_mutex_lock(&g_mutex);
                g_request = line;
                g_has_request = true;
                g_done = false;
                pthread_cond_broadcast(&g_request_ready);
                struct timespec deadline;
                clock_gettime(CLOCK_REALTIME, &deadline);
                deadline.tv_sec += 10;
                while (!g_done) {
                    if (pthread_cond_timedwait(&g_request_done, &g_mutex, &deadline) != 0) break;
                }
                if (g_done) {
                    response = g_response;
                } else {
                    response = "{\"ok\":false,\"error\":\"the game main thread did not answer within 10s\"}";
                }
                g_has_request = false;
                g_done = false;
                pthread_mutex_unlock(&g_mutex);
                response += "\n";
                ssize_t ignored = write(connection, response.c_str(), response.size());
                (void)ignored;
            }
        }
        close(connection);
    }
    return nullptr;
}

// ---------------------------------------------------------------- event pump hook

static IMP g_orig_next_event;

static id shim_next_event(id self, SEL _cmd, NSUInteger mask, id expiration, id mode,
                          BOOL dequeue) {
    drain_requests();
    return ((id (*)(id, SEL, NSUInteger, id, id, BOOL))g_orig_next_event)(self, _cmd, mask,
                                                                         expiration, mode, dequeue);
}

__attribute__((constructor)) static void uishim_init(void) {
    const char *path = getenv("PORTAL2_TEST_UI_SOCK");
    if (!path || !*path) return;
    @autoreleasepool {
        dlopen("/System/Library/Frameworks/AppKit.framework/AppKit", RTLD_NOW | RTLD_GLOBAL);
        Class application = NSClassFromString(@"NSApplication");
        Method method = class_getInstanceMethod(
            application, @selector(nextEventMatchingMask:untilDate:inMode:dequeue:));
        if (!method) {
            fprintf(stderr, "[uishim] NSApplication event pump method missing\n");
            return;
        }
        g_orig_next_event = method_setImplementation(method, (IMP)shim_next_event);
        pthread_t thread;
        if (pthread_create(&thread, nullptr, server_thread, strdup(path)) == 0) {
            pthread_detach(thread);
        } else {
            fprintf(stderr, "[uishim] could not start the socket thread\n");
        }
        fprintf(stderr, "[uishim] active on %s\n", path);
    }
}
