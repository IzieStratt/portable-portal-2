// chrome moves the real pointer when a page captures it, even without a window
#include <ApplicationServices/ApplicationServices.h>
static CGError warp(CGPoint point) { return kCGErrorSuccess; }
static CGError associate(boolean_t connected) { return kCGErrorSuccess; }
__attribute__((used, section("__DATA,__interpose"))) static const void *const calls[][2] = {
    {warp, CGWarpMouseCursorPosition}, {associate, CGAssociateMouseAndMouseCursorPosition}};
