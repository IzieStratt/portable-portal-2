// windows ignores the case of file names. a file that is missing under its own name is looked up in lowercase, which is
// how the server lists every file

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <string>
#include <wasi/api.h>
#include "mount.h"
#include "stats.h"

static std::string Lower( const char *pPath )
{
	std::string path( pPath );
	for ( char &c : path )
		c = tolower( (unsigned char)c );
	return path;
}

#define RETRY( ret, name, failed, params, first, second ) \
	extern "C" ret __real_##name params; \
	extern "C" ret __wrap_##name params \
	{ \
		CWait wait( WAIT_READS ); \
		ret result = __real_##name first; \
		if ( result == failed && errno == ENOENT ) \
		{ \
			std::string lower = Lower( pPath ); \
			result = __real_##name second; \
		} \
		return result; \
	}

RETRY( DIR *, opendir, NULL, ( const char *pPath ), ( pPath ), ( lower.c_str() ) )
RETRY( int, access, -1, ( const char *pPath, int mode ), ( pPath, mode ), ( lower.c_str(), mode ) )
RETRY( int, stat, -1, ( const char *pPath, struct stat *pInfo ), ( pPath, pInfo ), ( lower.c_str(), pInfo ) )
RETRY( int, lstat, -1, ( const char *pPath, struct stat *pInfo ), ( pPath, pInfo ), ( lower.c_str(), pInfo ) )

static std::string LinkTarget( const char *pPath )
{
	char target[1024];
	ssize_t length = readlink( pPath, target, sizeof( target ) );
	return std::string( target, length > 0 ? length : 0 );
}

static bool IsStored( const std::string &target ) { return !target.compare( 0, strlen( STORED_FILES ), STORED_FILES ); }

// where the browser keeps a file that the game writes, or nothing for a file that only this run needs
static std::string StoredPath( const char *pPath )
{
	std::string path = *pPath == '/' ? pPath : std::string( "/game/" ) + pPath, lower = Lower( path.c_str() );
	if ( !g_bKeepWrittenFiles || path.compare( 0, 6, "/game/" ) )
		return "";
	// the first two are stored as whole folders. a kept cache could hide a newer one from the server
	for ( const char *pSkipped : { "/puzzles/", "/save/", "/console.log", "/textwindow_temp.html", "/meminfo.txt", "/demoheader.tmp",
		"/steam_appid.txt", "/glshaders.cfg", ".cache" } )
	{
		if ( lower.find( pSkipped ) != std::string::npos )
			return "";
	}
	return STORED_FILES + path.substr( 6 );
}

extern "C" int __real_open( const char *pPath, int flags, ... );
extern "C" int __real_unlink( const char *pPath );

// puts a link to the stored file in place of nothing or of the link to the server's copy, which cannot be written
static void PrepareWrite( const char *pPath )
{
	std::string target = LinkTarget( pPath ), stored = StoredPath( pPath );
	if ( IsStored( target ) )
		return;
	struct stat info;
	const char *pName = strrchr( pPath, '/' );
	bool bFolder = !pName || ( !stat( std::string( pPath, pName - pPath ).c_str(), &info ) && S_ISDIR( info.st_mode ) );
	if ( !stored.empty() && bFolder )
	{
		MakeFolders( stored );
		int file = __real_open( stored.c_str(), O_CREAT | O_WRONLY, 0666 );
		if ( file == -1 )
			stored.clear();
		else
			close( file );
	}
	if ( !target.empty() )
		__real_unlink( pPath );
	if ( !stored.empty() && bFolder )
		symlink( stored.c_str(), pPath );
}

extern "C" int __wrap_unlink( const char *pPath )
{
	std::string target = LinkTarget( pPath );
	int result = __real_unlink( pPath );
	if ( !result && IsStored( target ) )
		__real_unlink( target.c_str() );
	return result;
}

extern "C" int __real_rename( const char *pFrom, const char *pTo );
extern "C" int __wrap_rename( const char *pFrom, const char *pTo )
{
	std::string from = LinkTarget( pFrom );
	if ( !IsStored( from ) )
		return __real_rename( pFrom, pTo );
	PrepareWrite( pTo );
	std::string to = LinkTarget( pTo );
	int result = __real_rename( from.c_str(), IsStored( to ) ? to.c_str() : pTo );
	if ( !result )
		__real_unlink( pFrom );
	return result;
}

extern "C" FILE *__real_fopen( const char *pPath, const char *pMode );
extern "C" FILE *__wrap_fopen( const char *pPath, const char *pMode )
{
	CWait wait( WAIT_READS );
	if ( *pMode != 'r' )
		PrepareWrite( pPath );
	FILE *pFile = __real_fopen( pPath, pMode );
	if ( !pFile && errno == ENOENT )
		pFile = __real_fopen( Lower( pPath ).c_str(), pMode );
	return pFile;
}

extern "C" int __wrap_open( const char *pPath, int flags, ... )
{
	CWait wait( WAIT_READS );
	va_list args;
	va_start( args, flags );
	int mode = flags & O_CREAT ? va_arg( args, int ) : 0;
	va_end( args );
	if ( !strcmp( pPath, "/proc/meminfo" ) )
	{
		pPath = "meminfo.txt";
		FILE *pInfo = fopen( pPath, "w" );
		// a wasm program can address no more
		fputs( "MemTotal:        4194304 kB\n", pInfo );
		fclose( pInfo );
	}
	if ( flags & O_TRUNC )
		PrepareWrite( pPath );
	int file = __real_open( pPath, flags, mode );
	if ( file == -1 && errno == ENOENT )
		file = __real_open( Lower( pPath ).c_str(), flags, mode );
	return file;
}

// how long the game waits here, for the statistics
#define TIMED( name, kind, params, values ) \
	extern "C" __wasi_errno_t __real___wasi_##name params; \
	extern "C" __wasi_errno_t __wrap___wasi_##name params { CWait wait( kind ); return __real___wasi_##name values; }

TIMED( fd_read, WAIT_READS, ( __wasi_fd_t file, const __wasi_iovec_t *pParts, size_t parts, __wasi_size_t *pDone ), ( file, pParts, parts, pDone ) )
TIMED( fd_pread, WAIT_READS, ( __wasi_fd_t file, const __wasi_iovec_t *pParts, size_t parts, __wasi_filesize_t offset, __wasi_size_t *pDone ), ( file, pParts, parts, offset, pDone ) )
TIMED( fd_write, WAIT_WRITES, ( __wasi_fd_t file, const __wasi_ciovec_t *pParts, size_t parts, __wasi_size_t *pDone ), ( file, pParts, parts, pDone ) )
TIMED( fd_close, WAIT_READS, ( __wasi_fd_t file ), ( file ) )

extern "C" int __real_emscripten_futex_wait( volatile void *pAddress, uint32_t value, double ms );
extern "C" int __wrap_emscripten_futex_wait( volatile void *pAddress, uint32_t value, double ms )
{
	CWait wait( WAIT_LOCKS );
	return __real_emscripten_futex_wait( pAddress, value, ms );
}
