// prints the name of a stand-in the first time the game reaches it. known-gaps.txt lists every name
#pragma once
#include <stdio.h>

#define STAND_IN( name ) \
	do \
	{ \
		static bool s_bSaid = false; \
		if ( !s_bSaid ) \
		{ \
			s_bSaid = true; \
			fprintf( stderr, "stand-in: %s\n", name ); \
		} \
	} while ( 0 )
