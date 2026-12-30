// Prints results of shared code that depend on the compiler or C library. run.py compares them with Visual C++'s.
#include <stdint.h>
#include "tier0/platform.h"
#include "tier1/keyvalues.h"
#include "tier1/fmtstr.h"
#include "tier1/strtools.h"
#include "tier1/utlbuffer.h"
#include "tier1/utlvector.h"
#include "filesystem/iasyncfilesystem.h"

struct Item
{
	int key;
	int id;
};

static int __cdecl ByKey( const Item *a, const Item *b )
{
	return a->key - b->key;
}

static void Sort( int count, int keys )
{
	CUtlVector<Item> items;
	for ( int i = 0; i < count; i++ )
	{
		Item item = { ( i * 7 ) % keys, i };
		items.AddToTail( item );
	}
	items.Sort( ByKey );
	printf( "sort %d items with %d keys:", count, keys );
	for ( int i = 0; i < count; i++ )
		printf( " %d", items[i].id );
	printf( "\n" );
}

static void Value( const char *text )
{
	char data[256];
	V_snprintf( data, sizeof( data ), "\"a\" { \"b\" \"%s\" }", text );
	KeyValues *kv = new KeyValues( "a" );
	kv->LoadFromBuffer( "test", data );
	printf( "keyvalue %s: type %d int %d\n", text, kv->GetDataType( "b" ), kv->GetInt( "b" ) );
	kv->deleteThis();
}

int main()
{
	Sort( 6, 1 );
	Sort( 9, 1 );
	Sort( 40, 1 );
	Sort( 40, 3 );
	Sort( 100, 13 );

	char text[16] = "abc";
	V_snprintf( text, sizeof( text ), "%s-%s", text, "def" );
	printf( "append to self: %s\n", text );
	int length = V_snprintf( text, sizeof( text ), "%s", "a string that does not fit" );
	printf( "overflow: %d %s\n", length, text );
	CFmtStrN<8> format( "%s", "a string that does not fit" );
	printf( "overflow in CFmtStr: %d %s\n", format.Length(), format.Access() );

	Value( "1.5" );
	Value( "0x10" );
	Value( "inf" );
	Value( "nan" );
	Value( "info_target" );
	Value( "2147483648" );
	Value( "-2147483649" );
	Value( "99999999999" );

	const char *numbers[] = { "0x10", " 0X1f", "inf", "-infinite", "nanobot", " +1.5e3x", ".5", "" };
	for ( int i = 0; i < ARRAYSIZE( numbers ); i++ )
		printf( "atof %s: %g\n", numbers[i], atof( numbers[i] ) );
	const char *integers[] = { "4294967295", "-3000000000", "0x10", " 12abc" };
	for ( int i = 0; i < ARRAYSIZE( integers ); i++ )
		printf( "atoi %s: %d\n", integers[i], atoi( integers[i] ) );

	const char *longs[] = { "4294967295", "4294967296", "-3000000000", "-1", "-4294967296", "0x", "0xffffffff", "0X1fz", " +017", "- 5", "" };
	for ( int i = 0; i < ARRAYSIZE( longs ); i++ )
	{
		for ( int radix = 0; radix <= 16; radix += radix ? 6 : 10 )
		{
			char number[32];
			V_strncpy( number, longs[i], sizeof( number ) );
			char *signedEnd, *unsignedEnd;
			int signedValue = strtol( number, &signedEnd, radix );
			unsigned int unsignedValue = strtoul( number, &unsignedEnd, radix );
			printf( "strtol %s in base %d: %d after %d, %u after %d\n", number, radix, signedValue, (int)( signedEnd - number ),
				unsignedValue, (int)( unsignedEnd - number ) );
		}
	}

	CUtlBuffer buffer( 0, 0, CUtlBuffer::TEXT_BUFFER );
	buffer.PutString( "300 -1 4294967296 99999999999" );
	int byteValue = buffer.GetUnsignedChar(), shortValue = buffer.GetUnsignedShort();
	unsigned int unsignedValue = buffer.GetUnsignedInt();
	printf( "text buffer: %d %d %u %d\n", byteValue, shortValue, unsignedValue, buffer.GetInt() );

	wchar_t wide[16];
	char narrow[32];
	V_UTF8ToUnicode( "a\xc3\xa9\xd0\x96\xe2\x82\xac", wide, sizeof( wide ) );
	printf( "from utf-8:" );
	for ( const wchar_t *c = wide; *c; c++ )
		printf( " %x", (unsigned int)*c );
	V_UnicodeToUTF8( wide, narrow, sizeof( narrow ) );
	printf( ", and back: %s\n", narrow );

	int first = rand(), second = rand();
	srand( 7 );
	printf( "rand: %d %d, seed 7: %d\n", first, second, rand() );

	char c = (char)200;
	printf( "char 200: %d\n", (int)c );
	printf( "INT32_MAX: %d bytes, enum %d bytes\n", (int)sizeof( INT32_MAX ), (int)sizeof( ASYNC_OP_FORCE_INT32 ) );
	return 0;
}
