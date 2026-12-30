// answers dlopen and dlsym from the modules linked into this program

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef void *( *CreateInterfaceFn )( const char *pName, int *pReturnCode );

#ifdef MAP_TOOLS
#define MODULES( X ) \
	X( filesystem_stdio ) X( materialsystem ) X( shaderapiempty ) X( stdshader_dx9 ) X( vphysics ) X( vrad_dll ) X( vstdlib ) X( vvis_dll )
#else
#define MODULES( X ) \
	X( client ) X( datacache ) X( engine ) X( filesystem_stdio ) X( inputsystem ) X( launcher ) X( localize ) \
	X( matchmaking ) X( materialsystem ) X( scenefilecache ) X( server ) X( shaderapidx9 ) X( shaderapiempty ) \
	X( soundemittersystem ) X( stdshader_dx9 ) X( studiorender ) X( togl ) X( valve_avi ) X( vaudio_miles ) \
	X( vgui2 ) X( vguimatsurface ) X( vphysics ) X( vscript ) X( vstdlib )
#endif

#define DECLARE( name ) extern "C" void *name##_CreateInterface( const char *, int * );
MODULES( DECLARE )

struct Module_t
{
	const char *m_pName;
	CreateInterfaceFn m_pFactory;
};

#define ENTRY( name ) { #name, name##_CreateInterface },
static Module_t s_Modules[] = { MODULES( ENTRY ) };

static const char *s_pError;

extern "C" void *__wrap_dlopen( const char *pPath, int )
{
	const char *pName = strrchr( pPath, '/' );
	pName = pName ? pName + 1 : pPath;
	if ( !strncmp( pName, "lib", 3 ) )
		pName += 3;
	size_t length = strcspn( pName, "." );
	for ( Module_t &module : s_Modules )
	{
		if ( strlen( module.m_pName ) == length && !strncmp( module.m_pName, pName, length ) )
			return &module;
	}
	s_pError = "No such file";
	return NULL;
}

extern "C" void *__wrap_dlsym( void *pModule, const char *pName )
{
	if ( pModule && !strcmp( pName, "CreateInterface" ) )
		return (void *)( (Module_t *)pModule )->m_pFactory;
	s_pError = "no such symbol";
	return NULL;
}

extern "C" int __wrap_dlclose( void * ) { return 0; }

extern "C" char *__wrap_dlerror()
{
	const char *pError = s_pError;
	s_pError = NULL;
	return (char *)pError;
}

