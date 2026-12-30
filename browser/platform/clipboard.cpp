// sdl keeps its own clipboard in a browser. this one is the system's

#include <mutex>
#include <string>
#include <SDL.h>
#include <emscripten.h>

extern "C" void Clipboard_Copy( const char *pText );

static std::mutex s_Lock;
static std::string s_Text;

static void Keep( const char *pText )
{
	std::lock_guard< std::mutex > lock( s_Lock );
	s_Text = pText;
}

// browsers give a page the text only when their user pastes
extern "C" EMSCRIPTEN_KEEPALIVE void Page_SetClipboard( const char *pText ) { Keep( pText ); }

extern "C" int __wrap_SDL_SetClipboardText( const char *pText )
{
	Keep( pText );
	Clipboard_Copy( pText );
	return 0;
}

extern "C" SDL_bool __wrap_SDL_HasClipboardText()
{
	std::lock_guard< std::mutex > lock( s_Lock );
	return s_Text.empty() ? SDL_FALSE : SDL_TRUE;
}

extern "C" char *__wrap_SDL_GetClipboardText()
{
	std::lock_guard< std::mutex > lock( s_Lock );
	return SDL_strdup( s_Text.c_str() );
}
