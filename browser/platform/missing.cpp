// calls that emscripten's c library lacks

#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <sys/time.h>
#include <unistd.h>
#include <emscripten.h>

extern "C" int futimes( int, const struct timeval [2] ) { return 0; }

// the game asks how busy the processor is while it hosts
extern "C" int getrusage( int, struct rusage *pUsage ) { *pUsage = {}; return 0; }

// leaving through the page's thread hangs or hides the reason. after a normal end the page loads itself again, and
// anything else stops at once and shows the stack
static void Stop( int nCode )
{
	if ( !nCode )
	{
		MAIN_THREAD_ASYNC_EM_ASM( { Module.onQuit(); } );
		for ( ;; )
			sleep( 1000 );
	}
	fprintf( stderr, "the game exited with code %d\n", nCode );
	abort();
}

extern "C" void __wrap__exit( int nCode ) { Stop( nCode ); }
extern "C" void __wrap_exit( int nCode ) { Stop( nCode ); }
