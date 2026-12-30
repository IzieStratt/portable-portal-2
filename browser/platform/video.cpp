// passes the polished video settings between the game and the page, which keeps them

#ifdef PORTAL2_POLISHED

#include <emscripten.h>
#include "video.h"

int Page_GetRenderScale() { return MAIN_THREAD_EM_ASM_INT( { return Module.renderScale(); } ); }
void Page_SetRenderScale( int percent ) { MAIN_THREAD_EM_ASM( { Module.setRenderScale( $0 ); }, percent ); }
int Page_IsFullscreen() { return MAIN_THREAD_EM_ASM_INT( { return Module.isFullscreen(); } ); }
void Page_SetFullscreen( int fullscreen ) { MAIN_THREAD_EM_ASM( { Module.setFullscreen( !!$0 ); }, fullscreen ); }

#endif
