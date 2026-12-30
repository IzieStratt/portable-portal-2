// Compiles HLSL with one of Microsoft's D3DX libraries. tools/shaders/build.py runs it under Wine.
// It reads a job per line, "source profile NAME=VALUE ...", and answers with two 32-bit numbers, whether
// the job failed and the size of what follows, and then the shader or the error text.

#include <windows.h>
#include <fcntl.h>
#include <float.h>
#include <io.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { const char *name, *value; } Macro;

typedef struct Buffer Buffer;
struct Buffer
{
	const struct
	{
		void *QueryInterface, *AddRef;
		ULONG ( WINAPI *Release )( Buffer * );
		void *( WINAPI *GetBufferPointer )( Buffer * );
		DWORD ( WINAPI *GetBufferSize )( Buffer * );
	} *vtable;
};

typedef struct
{
	const struct
	{
		HRESULT ( WINAPI *Open )( void *, int, const char *, const void *, const void **, UINT * );
		HRESULT ( WINAPI *Close )( void *, const void * );
	} *vtable;
} Include;

typedef HRESULT ( WINAPI *CompileFile_t )( const char *, const Macro *, Include *, const char *, const char *,
	DWORD, Buffer **, Buffer **, void ** );
typedef HRESULT ( WINAPI *Compile_t )( const char *, UINT, const Macro *, Include *, const char *, const char *,
	DWORD, Buffer **, Buffer **, void ** );

static HRESULT WINAPI Open( void *self, int type, const char *name, const void *parent, const void **data, UINT *size )
{
	FILE *file = fopen( name, "rb" );
	if ( !file )
		return E_FAIL;
	fseek( file, 0, SEEK_END );
	*size = ftell( file );
	rewind( file );
	char *text = malloc( *size + 1 );
	*size = fread( text, 1, *size, file );
	fclose( file );
	*data = text;
	return S_OK;
}

static HRESULT WINAPI Close( void *self, const void *data )
{
	free( (void *)data );
	return S_OK;
}

static void Reply( DWORD failed, const void *data, DWORD size )
{
	fwrite( &failed, 4, 1, stdout );
	fwrite( &size, 4, 1, stdout );
	fwrite( data, 1, size, stdout );
	fflush( stdout );
}

int main( int argc, char **argv )
{
	HMODULE library = LoadLibraryA( argv[1] );
	CompileFile_t compileFile = (CompileFile_t)GetProcAddress( library, "Proxy_D3DXCompileShaderFromFile" );
	Compile_t compile = (Compile_t)GetProcAddress( library, "D3DXCompileShader" );
	if ( !compileFile && !compile )
		return 1;

	typeof( *( (Include *)0 )->vtable ) vtable = { Open, Close };
	Include include = { &vtable };
	static char line[16384];
	_setmode( _fileno( stdout ), _O_BINARY );
	// the precision that visual c++ programs run with, because the compilers fold constants
	_controlfp( _PC_53, _MCW_PC );

	while ( fgets( line, sizeof( line ), stdin ) )
	{
		Macro macros[128] = { 0 };
		Buffer *shader = NULL, *errors = NULL;
		const char *source = strtok( line, " \r\n" ), *profile = strtok( NULL, " \r\n" );
		int count = 0;
		for ( char *word; count < 127 && ( word = strtok( NULL, " \r\n" ) ); count++ )
		{
			macros[count].name = word;
			word = strchr( word, '=' );
			*word = 0;
			macros[count].value = word + 1;
		}

		HRESULT result;
		if ( compileFile )
		{
			result = compileFile( source, macros, NULL, "main", profile, 0, &shader, &errors, NULL );
		}
		else
		{
			const void *data;
			UINT size;
			result = Open( &include, 0, source, NULL, &data, &size );
			if ( result == S_OK )
			{
				result = compile( data, size, macros, &include, "main", profile, 0, &shader, &errors, NULL );
				Close( &include, data );
			}
		}

		Buffer *answer = result == S_OK ? shader : errors;
		Reply( result != S_OK, answer ? answer->vtable->GetBufferPointer( answer ) : "",
			answer ? answer->vtable->GetBufferSize( answer ) : 0 );
		if ( shader )
			shader->vtable->Release( shader );
		if ( errors )
			errors->vtable->Release( errors );
	}
	return 0;
}
