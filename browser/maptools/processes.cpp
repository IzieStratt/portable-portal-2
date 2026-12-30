// stands in for vstdlib/processutils_posix.cpp. a page has no processes, so each map tool runs in a worker with memory
// of its own, and the files it needs and makes are copied

#include <dirent.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#include "vstdlib/iprocessutils.h"
#include "tier1/tier1.h"
#include "tier1/utlbuffer.h"
#include "tier1/utlstring.h"
#include "tier0/memdbgon.h"

extern "C"
{
void Process_AddFile( const char *pPath, const void *pData, int nSize );
int Process_Start( const char *pArgs );
int Process_Available( int nProcess );
int Process_Read( int nProcess, char *pBuffer, int nSize );
int Process_Code( int nProcess );
void Process_Stop( int nProcess );
}

class CPageProcess : public IProcess, public IPipeRead
{
public:
	CPageProcess( int nProcess ) : m_nProcess( nProcess ) {}

	// IProcess
	virtual void Release() { Abort(); delete this; }
	virtual void Abort() { Process_Stop( m_nProcess ); }
	virtual bool IsComplete() { return Process_Code( m_nProcess ) != -1; }
	virtual int WaitUntilComplete()
	{
		while ( !IsComplete() )
			ThreadSleep( 10 );
		return GetExitCode();
	}
	virtual int WriteStdin( char *, int ) { return 0; }
	virtual IPipeRead *GetStdout() { return this; }
	virtual IPipeRead *GetStderr() { return this; }
	virtual int GetExitCode() { return Process_Code( m_nProcess ); }

	// IPipeRead
	virtual int GetNumBytesAvailable() { return Process_Available( m_nProcess ); }
	virtual void ReadAvailable( CUtlString &text, int32 nMaxBytes )
	{
		int nBytes = MIN( GetNumBytesAvailable(), nMaxBytes );
		text.SetLength( nBytes );
		if ( nBytes > 0 )
			text.Get()[ Process_Read( m_nProcess, text.Get(), nBytes ) ] = 0;
	}
	virtual void ReadAvailable( CUtlBuffer *pOut, int32 nMaxBytes )
	{
		CUtlString text;
		ReadAvailable( text, nMaxBytes );
		pOut->Put( text.Get(), text.Length() );
	}
	virtual void ReadLine( CUtlString &text ) { ReadUntil( text, PIPEREAD_INFINITE, true ); }
	virtual void Read( CUtlString &text, int32 nBytes ) { ReadUntil( text, nBytes, false ); }

private:
	void ReadUntil( CUtlString &text, int nBytes, bool bLine )
	{
		text.Set( "" );
		while ( nBytes > 0 )
		{
			bool bComplete = IsComplete();
			char part[2] = {};
			if ( Process_Read( m_nProcess, part, 1 ) )
			{
				if ( bLine && part[0] == '\n' )
					return;
				text += part;
				nBytes--;
			}
			else if ( bComplete )
				return;
			else
				ThreadSleep( 1 );
		}
	}

	int m_nProcess;
};

// everything under the folder that is not a link to the server
static void AddFiles( const char *pFolder )
{
	DIR *pDir = opendir( pFolder );
	if ( !pDir )
		return;
	while ( dirent *pEntry = readdir( pDir ) )
	{
		if ( pEntry->d_name[0] == '.' )
			continue;
		char path[MAX_PATH];
		V_snprintf( path, sizeof( path ), "%s/%s", pFolder, pEntry->d_name );
		char target[MAX_PATH] = {};
		readlink( path, target, sizeof( target ) - 1 );
		struct stat info;
		if ( !V_strncmp( target, "/server/", 8 ) || stat( path, &info ) )
			continue;
		if ( S_ISDIR( info.st_mode ) )
			AddFiles( path );
		else if ( S_ISREG( info.st_mode ) )
		{
			CUtlBuffer data;
			data.EnsureCapacity( info.st_size );
			FILE *pFile = fopen( path, "rb" );
			if ( !pFile )
				continue;
			Process_AddFile( path, data.Base(), fread( data.Base(), 1, info.st_size, pFile ) );
			fclose( pFile );
		}
	}
	closedir( pDir );
}

class CPageProcessUtils : public CTier1AppSystem< IProcessUtils >
{
public:
	virtual IProcess *StartProcess( const char *pCommandLine, int nFlags, const char *pWorkingDir )
	{
		// one argument on each line
		CUtlString args;
		bool bQuoted = false, bInside = false;
		for ( const char *p = pCommandLine; *p; p++ )
		{
			if ( *p == '"' )
				bQuoted = !bQuoted;
			else if ( !bQuoted && V_isspace( *p ) )
				bInside = false;
			else
			{
				if ( !bInside && !args.IsEmpty() )
					args += "\n";
				bInside = true;
				char part[2] = { *p == '\\' ? '/' : *p };
				args += part;
			}
		}
		return Start( args );
	}
	virtual IProcess *StartProcess( int nArgs, const char **ppArgs, int nFlags, const char *pWorkingDir )
	{
		CUtlString args;
		for ( int i = 0; i < nArgs && ppArgs[i]; i++ )
		{
			if ( i )
				args += "\n";
			args += ppArgs[i];
		}
		return Start( args );
	}
	virtual int SimpleRunProcess( const char *, const char *, CUtlString * ) { return -1; }

private:
	IProcess *Start( const CUtlString &args )
	{
		AddFiles( "/game/sdk_content" );
		return new CPageProcess( Process_Start( args.Get() ) );
	}
};

static CPageProcessUtils s_ProcessUtils;
EXPOSE_SINGLE_INTERFACE_GLOBALVAR( CPageProcessUtils, IProcessUtils, PROCESS_UTILS_INTERFACE_VERSION, s_ProcessUtils );
