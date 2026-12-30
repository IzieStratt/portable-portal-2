// chrome without a window still uses the mac's real clipboard. this gives it another one
#include <CoreFoundation/CoreFoundation.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <unistd.h>
static id own(id self, SEL name) {
    CFStringRef title = CFStringCreateWithFormat(NULL, NULL, CFSTR("portal2-tests-%d"), getpgrp());
    id board = ((id (*)(id, SEL, CFStringRef))objc_msgSend)(self, sel_registerName("pasteboardWithName:"), title);
    CFRelease(title);
    return board;
}
__attribute__((constructor)) static void replace(void) {
    Class type = objc_getClass("NSPasteboard");
    method_setImplementation(class_getClassMethod(type, sel_registerName("generalPasteboard")), (IMP)own);
}
