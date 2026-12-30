// how the game's own code answers the calls that the translated Puzzle Maker makes
#pragma once
#include <string.h>
#include <string>
#include "memory.h"

// a function that the library calls, by the name it imports or as "Interface#slot".
// slots count as Microsoft's compiler does, which puts overloads in reverse
struct Adapter
{
	Adapter( const char *pName, int ( *pCall )( pm_call * ), int nFloatsIn = 0 );
	const char *name;
	pm_outside outside;
	Adapter *next;
};
#define PM_JOIN2( a, b ) a##b
#define PM_JOIN( a, b ) PM_JOIN2( a, b )
#define PM_ADAPTER( name, id, ... ) \
	static int id( pm_call * ); \
	static Adapter PM_JOIN( id, _adapter )( name, id, ##__VA_ARGS__ ); \
	static int id( pm_call *c )
#define FN( name, ... ) PM_ADAPTER( name, PM_JOIN( adapter, __COUNTER__ ), ##__VA_ARGS__ )

#define SELF ( c->ecx )
#define A( i ) ( c->args[i] )
#define S( va ) ( (char *)G( va ) )
#define SN( va ) ( ( va ) ? S( va ) : (char *)NULL )
#define BOOLARG( i ) ( ( A( i ) & 0xFF ) != 0 )
#define FARG( i ) ( *(const float *)&A( i ) )
static inline double DoubleArg( const uint32_t *p )
{
	double d;
	memcpy( &d, p, sizeof( d ) );
	return d;
}
#define RETURN_FLOAT( v ) ( c->st0 = ( v ), c->returns = PM_ST0 )
#define RETURN_64( v ) do { uint64_t v64 = ( v ); c->eax = (uint32_t)v64; c->edx = (uint32_t)( v64 >> 32 ); } while ( 0 )

uint32_t PM_Alloc( uint32_t nSize );
uint32_t PM_Realloc( uint32_t va, uint32_t nSize );
void PM_Free( uint32_t va );
// keeps old if it already says the same
uint32_t PM_String( uint32_t old, const char *pText );
int PM_Format( char *pOut, int nSize, const char *pFormat, const uint32_t *pArgs );

// a block of the library's memory that stands for one of the game's objects. the same object always gets the same block
uint32_t PM_Handle( const void *pObject, uint32_t nSize = 16 );
template < class T > T *PM_Object( uint32_t va )
{
	T *p = NULL;
	if ( va )
		memcpy( &p, G( va - 8 ), sizeof( p ) );
	return p;
}
// the same for an interface, with a table of the adapters named after it
uint32_t PM_Interface( const char *pName, const void *pObject );

uint32_t PM_Call( uint32_t va, uint32_t self, int nArgs = 0, uint32_t a0 = 0, uint32_t a1 = 0, uint32_t a2 = 0, uint32_t a3 = 0 );
uint32_t PM_Virtual( uint32_t self, int nSlot, int nArgs = 0, uint32_t a0 = 0, uint32_t a1 = 0, uint32_t a2 = 0, uint32_t a3 = 0 );
float PM_VirtualFloat( uint32_t self, int nSlot, int nArgs, uint32_t a0 = 0, uint32_t a1 = 0, uint32_t a2 = 0 );
uint32_t PM_Outside( const char *pName );

class KeyValues;
uint32_t PM_KeyValues( KeyValues *pKeyValues );
KeyValues *PM_HostKeyValues( uint32_t va );
// call before the game frees or takes over a tree
void PM_ForgetKeyValues( KeyValues *pKeyValues );

void PM_SetString( uint32_t va, const char *pText );
const char *PM_GetString( uint32_t va );
void PM_UpdateSettings();
