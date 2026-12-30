// makes the server's files appear in /game. folders are in memory, so the game can write there
// Module.files holds the address of the files, the first level or -, then a line for each file: its version, size, sizes of its pieces and path

#include <dirent.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>
#include <string>
#include <emscripten.h>
#include <emscripten/wasmfs.h>
#include "mount.h"

static char *s_pFiles;
// files.js reads the list on another thread
extern "C" EMSCRIPTEN_KEEPALIVE const char *Files_List() { return s_pFiles; }

void MakeFolders( const std::string &path )
{
	for ( size_t slash = path.find( '/', 1 ); slash != std::string::npos; slash = path.find( '/', slash + 1 ) )
		mkdir( path.substr( 0, slash ).c_str(), 0777 );
}

// puts links to the stored files in /game, over the server's
static void LinkStored( const std::string &folder )
{
	DIR *pFolder = opendir( ( STORED_FILES + folder ).c_str() );
	if ( !pFolder )
		return;
	while ( dirent *pEntry = readdir( pFolder ) )
	{
		if ( pEntry->d_name[0] == '.' )
			continue;
		std::string path = folder + pEntry->d_name, stored = STORED_FILES + path, local = "/game/" + path;
		struct stat info;
		if ( stat( stored.c_str(), &info ) )
			continue;
		if ( S_ISDIR( info.st_mode ) )
			LinkStored( path + "/" );
		// a file is empty when the page closed between opening and writing it
		else if ( info.st_size )
		{
			MakeFolders( local );
			unlink( local.c_str() );
			symlink( stored.c_str(), local.c_str() );
		}
	}
	closedir( pFolder );
}

bool g_bKeepWrittenFiles;

void KeepWrittenFiles()
{
	LinkStored( "" );
	g_bKeepWrittenFiles = true;
}

void MountContent()
{
	s_pFiles = (char *)MAIN_THREAD_EM_ASM_PTR( { return stringToNewUTF8( Module.files ); } );
	backend_t server = wasmfs_create_fetch_backend( "", 0 );
	wasmfs_create_directory( "/server", 0777, server );
	mkdir( "/game", 0777 );
	std::string list( s_pFiles );
	strtok( &list[0], "\n" );
	strtok( NULL, "\n" );
	while ( const char *pLine = strtok( NULL, "\n" ) )
	{
		const char *path = strchr( strchr( strchr( pLine, ' ' ) + 1, ' ' ) + 1, ' ' ) + 1;
		std::string remote = std::string( "/server/" ) + path;
		std::string local = std::string( "/game/" ) + path;
		MakeFolders( remote );
		MakeFolders( local );
		close( open( remote.c_str(), O_CREAT | O_RDONLY, 0777 ) );
		symlink( remote.c_str(), local.c_str() );
	}
	// a folder made with the browser's private storage is always its root
	wasmfs_create_directory( "/game/portal2/puzzles", 0777, wasmfs_create_opfs_backend() );
	mkdir( "/game/portal2/puzzles/save", 0777 );
	symlink( "/game/portal2/puzzles/save", "/game/portal2/SAVE" );
	// emscripten gives stored files the current time, and the game continues from the newest save
	char *pTimes = (char *)MAIN_THREAD_EM_ASM_PTR( { return stringToNewUTF8( Module.saveTimes || '' ); } );
	for ( char *pLine = strtok( pTimes, "\n" ); pLine; pLine = strtok( NULL, "\n" ) )
	{
		char *pName;
		time_t seconds = strtoll( pLine, &pName, 10 );
		timeval times[2] = { { seconds, 0 }, { seconds, 0 } };
		utimes( ( std::string( "/game/portal2/SAVE/" ) + ( pName + 1 ) ).c_str(), times );
	}
	free( pTimes );
	chdir( "/game" );
}
