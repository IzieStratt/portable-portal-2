// a plugin that opens saved puzzles and exports their maps. plugin_load calls it on the game's main thread
#if defined( _WIN32 )
__declspec( dllimport ) void *__stdcall GetModuleHandleA( const char * );
#define EXPORT __declspec( dllexport )
int _fltused;
static char *Client( void ) { return (char *)GetModuleHandleA( "client.dll" ); }
#elif defined( __APPLE__ )
#include <mach-o/dyld.h>
#include <string.h>
#define EXPORT __attribute__( ( visibility( "default" ) ) )
static char *Client( void )
{
	for ( uint32_t i = 0; i < _dyld_image_count(); i++ )
	{
		if ( strstr( _dyld_get_image_name( i ), "/client.dylib" ) )
			return (char *)_dyld_get_image_vmaddr_slide( i );
	}
	return 0;
}
#else
#define _GNU_SOURCE
#include <link.h>
#include <string.h>
#define EXPORT __attribute__( ( visibility( "default" ) ) )
static int Look( struct dl_phdr_info *pInfo, size_t nSize, void *pFound )
{
	if ( !strstr( pInfo->dlpi_name, "/client.so" ) )
		return 0;
	*(char **)pFound = (char *)pInfo->dlpi_addr;
	return 1;
}
static char *Client( void )
{
	char *pFound = 0;
	dl_iterate_phdr( Look, &pFound );
	return pFound;
}
#endif

#if defined( _WIN32 ) && !defined( _WIN64 )
#define METHOD __thiscall
#else
#define METHOD
#endif
typedef void ( METHOD *Method )( void * );
typedef void ( METHOD *TextMethod )( void *, const char * );
typedef void ( METHOD *BoolMethod )( void *, int );
// in IPuzzleMaker's order
enum { SHOW = 2, FRAME_UPDATE = 4, LOAD_PUZZLE = 19, SET_ACTIVE = 24, LEVEL_INIT_POST_ENTITY = 44, EXPORT_PUZZLE_DEV = 49 };

EXPORT void *CreateInterface( const char *pName, int *pResult )
{
	static const char *const puzzles[][2] = { PUZZLES };
	static int s_bDone;
	// the engine asks again for each older version of the interface
	if ( !s_bDone )
	{
		s_bDone = 1;
		Method **ppMaker = *(Method ***)( Client() + MAKER );
		struct { float realtime; int framecount; float absoluteframetime; } *pGlobals = *(void **)( Client() + GLOBALS );
		// the editor ignores frames until a level has loaded
		( *ppMaker )[LEVEL_INIT_POST_ENTITY]( ppMaker );
		for ( unsigned i = 0; i < sizeof( puzzles ) / sizeof( puzzles[0] ); i++ )
		{
			( (TextMethod)( *ppMaker )[LOAD_PUZZLE] )( ppMaker, puzzles[i][0] );
			( (BoolMethod)( *ppMaker )[SHOW] )( ppMaker, 1 );
			( (BoolMethod)( *ppMaker )[SET_ACTIVE] )( ppMaker, 1 );
			// the editor merges surfaces and routes indicators in its first frames, and skips a frame number it has seen
			for ( int nFrame = 0; nFrame < FRAMES; nFrame++ )
			{
				pGlobals->framecount++;
				pGlobals->absoluteframetime = 1.0f / 60;
				( (BoolMethod)( *ppMaker )[FRAME_UPDATE] )( ppMaker, 0 );
			}
			( (TextMethod)( *ppMaker )[EXPORT_PUZZLE_DEV] )( ppMaker, puzzles[i][1] );
			( (BoolMethod)( *ppMaker )[SET_ACTIVE] )( ppMaker, 0 );
			( (BoolMethod)( *ppMaker )[SHOW] )( ppMaker, 0 );
		}
	}
	if ( pResult )
		*pResult = 1;
	return 0;
}
