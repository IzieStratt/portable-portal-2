// Test-only VGUI bridge: drives panels through the engine's own interfaces.
//
// Compiled without AppKit (Valve's basetypes.h and objc.h both typedef BOOL),
// so the Objective-C transport in uishim.mm calls this from the main thread.
#pragma once
#include <string>

// Execute one tab-separated request and return one JSON object (no newline).
std::string uishim_handle(const std::string &line);
