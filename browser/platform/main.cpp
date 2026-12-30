// starts the launcher and passes commands from the page to the engine

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <atomic>
#include <mutex>
#include <string>
#include <vector>
#include <SDL.h>
#include <emscripten.h>
#include "tier0/platform.h"
#include "tier0/threadtools.h"
#include "cdll_int.h"
#include "icvar.h"
#include "mount.h"
#include "net.h"

extern "C" int launcher_LauncherMain( int argc, char **argv );
extern "C" void *engine_CreateInterface( const char *pName, int *pReturnCode );
extern "C" void *vstdlib_CreateInterface( const char *pName, int *pReturnCode );
extern "C" int __real_SDL_PollEvent( SDL_Event *pEvent );

static std::mutex s_CommandLock;
static std::string s_Commands, s_Resize;

extern "C" EMSCRIPTEN_KEEPALIVE void Page_Command( const char *pCommand )
{
	std::lock_guard< std::mutex > lock( s_CommandLock );
	s_Commands += pCommand;
	s_Commands += "\n";
}

#ifdef PORTAL2_POLISHED
static int s_nWantedWidth, s_nWantedHeight;
static float s_flWantedPixelsPerPoint, s_flPixelsPerPoint;

// a new density takes effect together with the resolution that the page asked for
extern "C" float Page_GetPixelsPerPoint( int width, int height )
{
	std::lock_guard< std::mutex > lock( s_CommandLock );
	if ( width == s_nWantedWidth && height == s_nWantedHeight )
		s_flPixelsPerPoint = s_flWantedPixelsPerPoint;
	return s_flPixelsPerPoint;
}

// the page follows its window's size when this exists
extern "C" EMSCRIPTEN_KEEPALIVE void Page_Resize( int width, int height, float pixelsPerPoint )
{
	char command[64];
	snprintf( command, sizeof( command ), "mat_setvideomode %d %d 1\n", width, height );
	std::lock_guard< std::mutex > lock( s_CommandLock );
	s_Resize = command;
	s_nWantedWidth = width;
	s_nWantedHeight = height;
	s_flWantedPixelsPerPoint = pixelsPerPoint;
}
#endif

// a page can close at any time without a word to the game, so settings are written soon after they change
static std::atomic< double > s_flSettingsChanged;

static void OnSettingChanged( IConVar *pVar, const char *, float )
{
	if ( pVar->IsFlagSet( FCVAR_ARCHIVE ) && !s_flSettingsChanged )
		s_flSettingsChanged = Plat_FloatTime();
}

static void WriteSettings( IVEngineClient *pEngine )
{
	static double s_flNext;
	static std::string s_Keys;
	double flNow = Plat_FloatTime();
	if ( flNow < s_flNext )
		return;
	s_flNext = flNow + 1;
	std::string keys;
	for ( int i = 0; i < BUTTON_CODE_LAST; i++ )
	{
		const char *pBinding = pEngine->Key_BindingForKey( (ButtonCode_t)i );
		keys += pBinding ? pBinding : "";
		keys += '\n';
	}
	if ( s_Keys.empty() )
		( (ICvar *)vstdlib_CreateInterface( CVAR_INTERFACE_VERSION, NULL ) )->InstallGlobalChangeCallback( OnSettingChanged );
	else if ( keys != s_Keys && !s_flSettingsChanged )
		s_flSettingsChanged = flNow;
	s_Keys = keys;
	if ( s_flSettingsChanged && flNow - s_flSettingsChanged > 1 )
	{
		s_flSettingsChanged = 0;
		pEngine->ClientCmd_Unrestricted( "host_writeconfig" );
	}
}

// the launcher polls once per frame, on the main thread of the game
extern "C" int __wrap_SDL_PollEvent( SDL_Event *pEvent )
{
	std::string commands;
	static IVEngineClient *pEngine;
	{
		std::lock_guard< std::mutex > lock( s_CommandLock );
		commands.swap( s_Commands );
		if ( !pEngine )
			pEngine = (IVEngineClient *)engine_CreateInterface( VENGINE_CLIENT_INTERFACE_VERSION, NULL );
		// a new resolution during loading makes the engine load much of the level again
		if ( !s_Resize.empty() && !pEngine->IsDrawingLoadingImage() && ( !pEngine->IsConnected() || pEngine->IsInGame() ) )
		{
			commands += s_Resize;
			s_Resize.clear();
		}
	}
#ifdef PORTAL2_POLISHED
	commands += Net_Frame( pEngine );
#endif
	if ( !commands.empty() )
		pEngine->ClientCmd_Unrestricted( commands.c_str() );
	WriteSettings( pEngine );
	return __real_SDL_PollEvent( pEvent );
}

// the launcher asks every frame. it wants the mouse while the game hides the cursor
extern "C" void __wrap_SDL_SetWindowGrab( SDL_Window *, SDL_bool bGrab )
{
	static int s_nLast = -1;
	if ( bGrab == s_nLast )
		return;
	s_nLast = bGrab;
	MAIN_THREAD_ASYNC_EM_ASM( { Module.onCapture( !!$0 ); }, bGrab );
}

int main( int argc, char **argv )
{
	// global constructors ran on the page's own thread, which must never block
	DeclareCurrentThreadIsMainThread();
	EM_ASM( { Error.stackTraceLimit = 60; } );
	MountContent();
	KeepWrittenFiles();
#ifdef PORTAL2_POLISHED
	s_flPixelsPerPoint = MAIN_THREAD_EM_ASM_DOUBLE( { return pixelsPerPoint(); } );
	// the row for it is hidden, and an earlier version could have turned it off
	std::vector< std::string > options( argv, argv + argc );
	options.insert( options.end(), { "+mat_vsync", "1", "-novid" } );
	Net_Start( options );
	std::vector< char * > args;
	for ( std::string &option : options )
		args.push_back( option.data() );
	args.push_back( NULL );
	return launcher_LauncherMain( args.size() - 1, args.data() );
#else
	return launcher_LauncherMain( argc, argv );
#endif
}
