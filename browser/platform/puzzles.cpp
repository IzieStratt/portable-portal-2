// keeps the puzzle that a player chose in the file picker until the menu asks for it

#include <mutex>
#include <string>
#include <emscripten.h>
#include "puzzles.h"

static std::mutex s_Lock;
static std::string s_Chosen;
static bool s_bChosen;

extern "C" EMSCRIPTEN_KEEPALIVE void Page_PuzzleChosen( const char *pData, int size )
{
	std::lock_guard< std::mutex > lock( s_Lock );
	s_Chosen.assign( pData, size );
	s_bChosen = true;
}

extern "C" bool Puzzles_TakeChosen( void ( *pfnTake )( const char *pData, int size ) )
{
	std::string text;
	{
		std::lock_guard< std::mutex > lock( s_Lock );
		if ( !s_bChosen )
			return false;
		s_bChosen = false;
		text.swap( s_Chosen );
	}
	pfnTake( text.data(), text.size() );
	return true;
}
