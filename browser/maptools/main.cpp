// runs one map tool. the first argument names it, as on a command line

#include <dirent.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <string>
#include <vector>
#include <emscripten.h>
#include "tier0/threadtools.h"
#include "../platform/mount.h"
#include "../platform/stats.h"

extern "C" int vbsp___main_argc_argv( int argc, char **argv );
extern "C" int vvis_launcher___main_argc_argv( int argc, char **argv );
extern "C" int vrad_launcher___main_argc_argv( int argc, char **argv );

// platform/paths.cpp times its waits for the game's statistics, and a tool has none
CWait::CWait( Wait_t kind ) {}
CWait::~CWait() {}

// only what the tool wrote and what the game sent are files. the rest are links to the server
static void SendFiles( const std::string &folder )
{
	DIR *pDir = opendir( folder.c_str() );
	if ( !pDir )
		return;
	while ( dirent *pEntry = readdir( pDir ) )
	{
		std::string path = folder + "/" + pEntry->d_name;
		struct stat info;
		if ( pEntry->d_name[0] == '.' || lstat( path.c_str(), &info ) )
			continue;
		if ( S_ISDIR( info.st_mode ) )
			SendFiles( path );
		else if ( S_ISREG( info.st_mode ) )
		{
			std::vector< char > data( info.st_size );
			FILE *pFile = fopen( path.c_str(), "rb" );
			size_t size = pFile ? fread( data.data(), 1, data.size(), pFile ) : 0;
			if ( pFile )
				fclose( pFile );
			MAIN_THREAD_EM_ASM( {
				postMessage( { path: UTF8ToString( $0 ), bytes: new Uint8Array( HEAPU8.subarray( $1, $1 + $2 ) ) } );
			}, path.c_str(), data.data(), size );
		}
	}
	closedir( pDir );
}

// the game ends this worker when it gets the code
static void Finish( int nCode )
{
	static pthread_mutex_t s_Once = PTHREAD_MUTEX_INITIALIZER;
	pthread_mutex_lock( &s_Once );
	fflush( NULL );
	SendFiles( "/game/sdk_content" );
	MAIN_THREAD_EM_ASM( { postMessage( { code: $0 } ); }, nCode );
	for ( ;; )
		ThreadSleep( 1000 );
}

extern "C" void __wrap_exit( int nCode ) { Finish( nCode ); }
extern "C" void __wrap__exit( int nCode ) { Finish( nCode ); }

int main( int argc, char **argv )
{
	DeclareCurrentThreadIsMainThread();
	MountContent();
	MAIN_THREAD_EM_ASM( {
		for ( const [ path, bytes ] of Module.given )
		{
			FS.mkdirTree( path.slice( 0, path.lastIndexOf( "/" ) ) );
			try { FS.unlink( path ); } catch {}
			FS.writeFile( path, bytes );
		}
		Module.given = null;
	} );
	argc--;
	argv++;
	const char *pName = strrchr( argv[0], '/' );
	pName = pName ? pName + 1 : argv[0];
	if ( !strcmp( pName, "vbsp" ) )
		Finish( vbsp___main_argc_argv( argc, argv ) );
	if ( !strcmp( pName, "vvis" ) )
		Finish( vvis_launcher___main_argc_argv( argc, argv ) );
	if ( !strcmp( pName, "vrad" ) )
		Finish( vrad_launcher___main_argc_argv( argc, argv ) );
	printf( "there is no map tool called %s\n", pName );
	Finish( 1 );
}
