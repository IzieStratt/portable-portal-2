#pragma once

extern "C" void Puzzles_Choose( int limit );		// reads one byte more from a larger file
extern "C" void Puzzles_Download( const char *pName, const void *pData, int size );
// passes on the chosen file, once. false when there is none
extern "C" bool Puzzles_TakeChosen( void ( *pfnTake )( const char *pData, int size ) );
