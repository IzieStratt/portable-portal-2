/* Test-only: make a test game's window genuinely invisible.
 *
 * DYLD-injected into portal2_osx by the harness (tools/tests/campaign/run.py)
 * when PORTAL2_TEST_WINDOW=1. With PORTAL2_TEST_WINDOW=visible it only turns system
 * sounds off, for the one check that needs the real screen. Nothing here is part of
 * the game: the game still creates and shows its normal SDL window, and this shim
 * only changes how the WindowServer is allowed to present it.
 *
 * Why a shim: `-negx 6000 -negy 6000` is clamped by AppKit's
 * constrainFrameRect:toScreen: to the edge of a display, so the window still
 * lands partly on screen (measured: requested -6000, got x=-600, onscreen).
 * SDL_MAC_BACKGROUND_APP and the SDL_WINDOW_ACTIVATE_* hints only stop focus
 * stealing; the window is still composited, listed by the Dock/Mission Control
 * and visible through translucent windows.
 *
 * What it does to every NSWindow:
 *   - alpha 0, not opaque, clear background (nothing is composited). The
 *     WindowServer takes a window for opaque until it is first shown, so each new
 *     window is shown once, transparent and off every display, and taken off again
 *   - collection behavior Transient | Stationary | IgnoresCycle |
 *     CanJoinAllSpaces | FullScreenNone: excluded from Mission Control/Expose,
 *     from Cmd-` window cycling and from full screen, in every Space
 *   - ignoresMouseEvents, never key, never main, excluded from the Window menu
 *   - constrainFrameRect:toScreen: returns the proposed rect unchanged, so the
 *     window really goes off screen instead of being clamped to a display edge
 *   - the application runs as a UIElement/Accessory process: no Dock tile, no
 *     Cmd-Tab entry, no activation, so it cannot take focus
 *   - SDL is told that the window has the keyboard, because the engine sleeps
 *     50 ms in every frame without it (NOT_FOCUS_SLEEP). Moving the cursor or
 *     holding it still is turned off, so the person at the Mac keeps the mouse
 *   - no system sounds, and key events stop at SDL. AppKit plays the alert sound
 *     for a key that no window takes, and this window never takes any
 *   - going full screen ends the game with a message, because it would move the
 *     person at the Mac to another Space. Display modes cannot be changed
 *
 * GL keeps rendering to its own drawable, so the engine's `jpeg`/`screenshot`
 * still read real pixels (verified by tools/tests/test_windowshim.py).
 *
 * Environment:
 *   PORTAL2_TEST_WINDOW=1                  enable (required)
 *   PORTAL2_TEST_WINDOW_PARK=x,y           off-screen origin (default -30000,-30000)
 *   PORTAL2_TEST_WINDOW_MODE=alpha|orderout|alpha+orderout   default alpha
 *   PORTAL2_TEST_ACTIVATION_POLICY=accessory|prohibited      default accessory
 */
#import <AppKit/AppKit.h>
#import <AudioToolbox/AudioToolbox.h>
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int g_enabled = 0;
static int g_order_out = 0;
static NSPoint g_park = {-30000, -30000};
static NSInteger g_policy = NSApplicationActivationPolicyAccessory;

static IMP g_orig_init_with_content;
static IMP g_orig_constrain;
static IMP g_orig_order_front;
static IMP g_orig_order_front_regardless;
static IMP g_orig_make_key_and_order_front;
static IMP g_orig_make_key_window;
static IMP g_orig_set_activation_policy;
static IMP g_orig_activate;
static IMP g_orig_send_event;
static IMP g_orig_toggle_full_screen;

static void configure_window(NSWindow *window) {
    if (!g_enabled || window == nil) return;
    @try {
        /* Invisible to the compositor, and to any snapshot Mission Control
           might take of the window. */
        [window setAlphaValue:0.0];
        [window setOpaque:NO];
        [window setBackgroundColor:[NSColor clearColor]];
        /* Out of Mission Control/Expose, out of Cmd-` cycling, in every Space,
           never full screen. */
        [window setCollectionBehavior:(NSWindowCollectionBehaviorCanJoinAllSpaces |
                                       NSWindowCollectionBehaviorStationary |
                                       NSWindowCollectionBehaviorIgnoresCycle |
                                       NSWindowCollectionBehaviorTransient |
                                       NSWindowCollectionBehaviorFullScreenNone)];
        [window setIgnoresMouseEvents:YES];
        [window setExcludedFromWindowsMenu:YES];
        [window setCanHide:NO];
        [window setHidesOnDeactivate:NO];
        /* Park it far outside every display. AppKit clamps frame origins in
           constrainFrameRect:toScreen:, which is neutralised below; setFrameOrigin:
           still re-runs that clamp, so the swizzled version accepts this. */
        [window setFrameOrigin:g_park];
        if (g_order_out) {
            [window orderOut:nil];
        }
    } @catch (NSException *exception) {
        fprintf(stderr, "[windowshim] configure failed: %s\n",
                [[exception description] UTF8String]);
    }
}

static id shim_init_with_content(id self, SEL _cmd, NSRect rect, NSUInteger style,
                                 NSBackingStoreType backing, BOOL defer) {
    id window = ((id (*)(id, SEL, NSRect, NSUInteger, NSBackingStoreType, BOOL))g_orig_init_with_content)(
        self, _cmd, rect, style, backing, defer);
    configure_window(window);
    [window setAnimationBehavior:NSWindowAnimationBehaviorNone];
    [window orderBack:nil];
    [window orderOut:nil];
    fprintf(stderr, "[windowshim] configured new window\n");
    return window;
}

/* AppKit clamps every window to the union of the displays here. Returning the
   proposed rect unchanged is what makes an off-screen test window possible. */
static NSRect shim_constrain(id self, SEL _cmd, NSRect frame_rect, NSWindow *screen) {
    (void)self; (void)_cmd; (void)screen;
    return frame_rect;
}

static void tell_focused(id window) {
    /* the game raises its window every frame, and AppKit tells a window that is already key nothing */
    static id focused;
    if (window == focused) return;
    focused = window;
    [[NSNotificationCenter defaultCenter] postNotificationName:NSWindowDidBecomeKeyNotification
                                                        object:window];
}

static CGError shim_warp(CGPoint point) {
    (void)point;
    return kCGErrorSuccess;
}

static CGError shim_move(CGDirectDisplayID display, CGPoint point) {
    (void)display; (void)point;
    return kCGErrorSuccess;
}

static CGError shim_associate(boolean_t connected) {
    (void)connected;
    return kCGErrorSuccess;
}

static void shim_sound(SystemSoundID sound) {
    (void)sound;
}

static void shim_sound_then(SystemSoundID sound, void (^done)(void)) {
    (void)sound;
    if (done) dispatch_async(dispatch_get_main_queue(), done);
}

static void shim_beep(void) {
}

static CGError shim_display_mode(CGDirectDisplayID display, CGDisplayModeRef mode,
                                 CFDictionaryRef options) {
    (void)display; (void)mode; (void)options;
    return kCGErrorFailure;
}

static CGError shim_capture(CGDirectDisplayID display) {
    (void)display;
    return kCGErrorFailure;
}

static CGError shim_capture_all(void) {
    return kCGErrorFailure;
}

__attribute__((used, section("__DATA,__interpose"))) static const void *const g_calls[][2] = {
    {shim_warp, CGWarpMouseCursorPosition},
    {shim_move, CGDisplayMoveCursorToPoint},
    {shim_associate, CGAssociateMouseAndMouseCursorPosition},
    {shim_sound, AudioServicesPlayAlertSound},
    {shim_sound, AudioServicesPlaySystemSound},
    {shim_sound_then, AudioServicesPlayAlertSoundWithCompletion},
    {shim_sound_then, AudioServicesPlaySystemSoundWithCompletion},
    {shim_beep, NSBeep},
    {shim_display_mode, CGDisplaySetDisplayMode},
    {shim_capture, CGDisplayCapture},
    {shim_capture_all, CGCaptureAllDisplays},
};

/* SDL's application class handles each event before it passes it on to this one. */
static void shim_send_event(id self, SEL _cmd, NSEvent *event) {
    if (event.type == NSEventTypeKeyDown || event.type == NSEventTypeKeyUp) return;
    ((void (*)(id, SEL, NSEvent *))g_orig_send_event)(self, _cmd, event);
}

static void shim_toggle_full_screen(id self, SEL _cmd, id sender) {
    (void)self; (void)_cmd; (void)sender;
    fprintf(stderr, "[windowshim] a hidden test game tried to go full screen, so it was stopped\n");
    _exit(1);
}

static void shim_order_front(id self, SEL _cmd) {
    configure_window(self);
    ((void (*)(id, SEL))g_orig_order_front)(self, _cmd);
    configure_window(self);
    tell_focused(self);
}

static void shim_order_front_regardless(id self, SEL _cmd) {
    configure_window(self);
    ((void (*)(id, SEL))g_orig_order_front_regardless)(self, _cmd);
    configure_window(self);
    tell_focused(self);
}

static void shim_make_key_and_order_front(id self, SEL _cmd) {
    /* Never take focus: order it in, but do not make it key. */
    configure_window(self);
    ((void (*)(id, SEL))g_orig_order_front)(self, _cmd);
    configure_window(self);
    tell_focused(self);
}

static void shim_make_key_window(id self, SEL _cmd) {
    (void)self; (void)_cmd;
}

static BOOL shim_set_activation_policy(id self, SEL _cmd, NSInteger policy) {
    (void)policy;
    return ((BOOL (*)(id, SEL, NSInteger))g_orig_set_activation_policy)(self, _cmd, g_policy);
}

static void shim_activate(id self, SEL _cmd, BOOL ignoring) {
    (void)self; (void)_cmd; (void)ignoring;
}

static void swizzle(Class cls, SEL selector, IMP replacement, IMP *original) {
    Method method = class_getInstanceMethod(cls, selector);
    if (!method) {
        fprintf(stderr, "[windowshim] missing -[%s %s]\n", class_getName(cls),
                sel_getName(selector));
        return;
    }
    *original = method_setImplementation(method, replacement);
}

__attribute__((constructor)) static void windowshim_init(void) {
    const char *enabled = getenv("PORTAL2_TEST_WINDOW");
    if (!enabled || !*enabled || strcmp(enabled, "0") == 0) return;
    int visible = strcmp(enabled, "visible") == 0;
    g_enabled = !visible;
    const char *mode = getenv("PORTAL2_TEST_WINDOW_MODE");
    if (mode && strstr(mode, "orderout")) g_order_out = 1;
    const char *park = getenv("PORTAL2_TEST_WINDOW_PARK");
    if (park && strchr(park, ',')) {
        double x = 0, y = 0;
        if (sscanf(park, "%lf,%lf", &x, &y) == 2) g_park = NSMakePoint(x, y);
    }
    const char *policy = getenv("PORTAL2_TEST_ACTIVATION_POLICY");
    if (policy && strcmp(policy, "prohibited") == 0) {
        g_policy = NSApplicationActivationPolicyProhibited;
    }
    @autoreleasepool {
        /* AppKit is linked by SDL, but the class objects must exist before we
           can swizzle them. */
        dlopen("/System/Library/Frameworks/AppKit.framework/AppKit", RTLD_NOW | RTLD_GLOBAL);
        Class window = NSClassFromString(@"NSWindow");
        Class application = NSClassFromString(@"NSApplication");
        if (!window || !application) {
            fprintf(stderr, "[windowshim] AppKit classes unavailable\n");
            g_enabled = 0;
            return;
        }
        swizzle(application, @selector(sendEvent:), (IMP)shim_send_event, &g_orig_send_event);
        if (visible) {
            fprintf(stderr, "[windowshim] active (sounds off, window visible)\n");
            return;
        }
        swizzle(window, @selector(initWithContentRect:styleMask:backing:defer:),
                (IMP)shim_init_with_content, &g_orig_init_with_content);
        swizzle(window, @selector(constrainFrameRect:toScreen:), (IMP)shim_constrain,
                &g_orig_constrain);
        swizzle(window, @selector(orderFront:), (IMP)shim_order_front, &g_orig_order_front);
        swizzle(window, @selector(orderFrontRegardless), (IMP)shim_order_front_regardless,
                &g_orig_order_front_regardless);
        swizzle(window, @selector(makeKeyAndOrderFront:), (IMP)shim_make_key_and_order_front,
                &g_orig_make_key_and_order_front);
        swizzle(window, @selector(makeKeyWindow), (IMP)shim_make_key_window,
                &g_orig_make_key_window);
        swizzle(application, @selector(setActivationPolicy:), (IMP)shim_set_activation_policy,
                &g_orig_set_activation_policy);
        swizzle(application, @selector(activateIgnoringOtherApps:), (IMP)shim_activate,
                &g_orig_activate);
        swizzle(window, @selector(toggleFullScreen:), (IMP)shim_toggle_full_screen,
                &g_orig_toggle_full_screen);
        fprintf(stderr, "[windowshim] active (mode=%s policy=%s park=%.0f,%.0f)\n",
                g_order_out ? "alpha+orderout" : "alpha",
                g_policy == NSApplicationActivationPolicyProhibited ? "prohibited" : "accessory",
                g_park.x, g_park.y);
    }
}
