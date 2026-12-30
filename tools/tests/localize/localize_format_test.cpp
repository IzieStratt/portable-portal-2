// Public-interface test for ILocalize (Localize_001) string construction.
//
// Loads bin/localize.dylib through CreateInterface exactly as the engine does, then
// exercises the two documented format families from public/localize/ilocalize.h:
//   - varargs templates: positional %s1..%s9 with string arguments, and a literal percent sign
//   - KeyValues overloads: named %variable% lookups with string, integer and unicode values
// plus token-name/index lookups after AddString. It checks bounded, NUL-terminated output for
// char and wchar buffers and that truncation keeps a prefix (no partial or skipped code points).
//
// Build/run with tools/tests/localize/run.sh. Exit code is the number of failures.

#include "localize/ilocalize.h"
#include "tier1/interface.h"
#include "tier1/keyvalues.h"
#include "tier1/strtools.h"

#include <dlfcn.h>
#include <locale.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
#include <string>

static int g_Failures = 0;

static std::string ToUtf8( const wchar_t *w )
{
	std::string out;
	for ( ; w && *w; ++w )
	{
		unsigned int c = (unsigned int)*w;
		if ( c < 0x80 ) out += (char)c;
		else if ( c < 0x800 ) { out += (char)( 0xC0 | ( c >> 6 ) ); out += (char)( 0x80 | ( c & 0x3F ) ); }
		else if ( c < 0x10000 ) { out += (char)( 0xE0 | ( c >> 12 ) ); out += (char)( 0x80 | ( ( c >> 6 ) & 0x3F ) ); out += (char)( 0x80 | ( c & 0x3F ) ); }
		else { out += (char)( 0xF0 | ( c >> 18 ) ); out += (char)( 0x80 | ( ( c >> 12 ) & 0x3F ) ); out += (char)( 0x80 | ( ( c >> 6 ) & 0x3F ) ); out += (char)( 0x80 | ( c & 0x3F ) ); }
	}
	return out;
}

static std::string Hex( const char *s, int nBytes = -1 )
{
	std::string out;
	for ( int i = 0; ( nBytes < 0 ? s[i] != 0 : i < nBytes ); ++i ) { char b[4]; snprintf( b, sizeof( b ), "%02x", (unsigned char)s[i] ); out += b; }
	return out;
}

static void Expect( const char *what, const std::string &got, const std::string &want )
{
	if ( got == want )
	{
		printf( "  PASS  %s -> \"%s\"\n", what, got.c_str() );
		return;
	}
	++g_Failures;
	printf( "  FAIL  %s -> \"%s\" [%s] (want \"%s\" [%s])\n", what, got.c_str(), Hex( got.c_str() ).c_str(), want.c_str(), Hex( want.c_str() ).c_str() );
}

// Check the bounded string and the guard byte immediately outside the supplied buffer.
static void ExpectBytes( const char *what, const char *got, int nBytes, const char *want )
{
	std::string g( got, strnlen( got, nBytes ) ), w( want );
	if ( g == w && g.size() < (size_t)nBytes && (unsigned char)got[nBytes] == 0x7F )
	{
		printf( "  PASS  %s -> \"%s\" [%s]\n", what, g.c_str(), Hex( got, nBytes ).c_str() );
		return;
	}
	++g_Failures;
	printf( "  FAIL  %s -> \"%s\" [%s] (want \"%s\" [%s])\n", what, g.c_str(), Hex( got, nBytes ).c_str(), w.c_str(), Hex( want ).c_str() );
}

static void ExpectW( const char *what, const wchar_t *got, const wchar_t *want )
{
	Expect( what, ToUtf8( got ), ToUtf8( want ) );
}

static void ExpectYes( const char *what, bool b )
{
	Expect( what, b ? "yes" : "no", "yes" );
}

// Replace every byte of a buffer with 0x7F so unwritten tails are visible.
static void Poison( void *buf, int bytes )
{
	memset( buf, 0x7F, (size_t)bytes );
}

int main( int argc, char **argv )
{
	// SDK UTF-8 conversion uses the process locale on POSIX, as the game does.
	if ( !setlocale( LC_CTYPE, "en_US.UTF-8" ) ) return 1;
	const char *libPath = ( argc > 1 ) ? argv[1] : "build_macos/game/bin/localize.dylib";
	void *hLib = dlopen( libPath, RTLD_NOW | RTLD_LOCAL );
	if ( !hLib )
	{
		printf( "Cannot load %s: %s\n", libPath, dlerror() );
		return 1;
	}
	CreateInterfaceFn factory = (CreateInterfaceFn)dlsym( hLib, "CreateInterface" );
	if ( !factory )
	{
		printf( "localize.dylib exports no CreateInterface\n" );
		return 1;
	}
	ILocalize *loc = (ILocalize *)factory( LOCALIZE_INTERFACE_VERSION, NULL );
	if ( !loc )
	{
		printf( "CreateInterface(%s) returned NULL\n", LOCALIZE_INTERFACE_VERSION );
		return 1;
	}

	wchar_t out[512];
	char cout8[512];
	wchar_t a[64], b[64], c[64], d[64];
	wcscpy( a, L"Alpha" );
	wcscpy( b, L"Bravo" );
	wcscpy( c, L"Charlie" );
	wcscpy( d, L"Delta" );

	printf( "Varargs, positional (wchar_t):\n" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"Game will restart in %s1 %s2", 2, a, b );
	ExpectW( "in order", out, L"Game will restart in Alpha Bravo" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%s2 before %s1", 2, a, b );
	ExpectW( "out of order", out, L"Bravo before Alpha" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%s1/%s1/%s2/%s1", 2, a, b );
	ExpectW( "repeated", out, L"Alpha/Alpha/Bravo/Alpha" );

	loc->ConstructString( out, sizeof( out ), L"%s1", 1, L"%s2 50% %n" );
	ExpectW( "argument text is not a format", out, L"%s2 50% %n" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%s1% COMPLETED", 2, a, b );
	ExpectW( "literal percent", out, L"Alpha% COMPLETED" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%s2 %s3 %s1 %s2", 4, a, b, c, d );
	ExpectW( "four args permuted", out, L"Bravo Charlie Alpha Bravo" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%d1 of %d2, 100%%", 2, 3, 4 );
	ExpectW( "%dN unsupported stays literal", out, L"%d1 of %d2, 100%" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%s and %sx", 2, a, b );
	ExpectW( "bare %s stays literal", out, L"%s and %sx" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%s1", 2, a, b );
	ExpectW( "unused args ignored", out, L"Alpha" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%s3", 2, a, b );
	ExpectW( "missing arg keeps text", out, L"%s3" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%s0 %s10 %", 2, a, b );
	ExpectW( "%s0 literal, %s10 is %s1 + \"0\"", out, L"%s0 Alpha0 %" );

	// Non-ASCII: Cyrillic, Greek, Latin-1, CJK and an astral emoji through wide and UTF-8 values.
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"\u041f\u0440\u0438\u0432\u0435\u0442 %s1 \u00e9\u00e8 %s2", 2, L"\u03b1\u03b2\u03b3", L"\U0001F600" );
	ExpectW( "wide non-ASCII values and literals", out, L"\u041f\u0440\u0438\u0432\u0435\u0442 \u03b1\u03b2\u03b3 \u00e9\u00e8 \U0001F600" );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"\u6e2c\u8a66 %s1", 1, L"\u0416" );
	ExpectW( "CJK literal with Cyrillic value", out, L"\u6e2c\u8a66 \u0416" );

	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, sizeof( cout8 ), "%s1 %s2", 2, "\xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82", "\xf0\x9f\x98\x80" );
	Expect( "char UTF-8 values", cout8, "\xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82 \xf0\x9f\x98\x80" );

	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, sizeof( cout8 ), "%s1\xe2\x82\xacx", 1, "\xd0\x9f" );
	Expect( "char non-ASCII literal", cout8, "\xd0\x9f\xe2\x82\xacx" );

	// A multi-byte code point that does not fit must stop output, not be skipped for a later suffix.
	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, 5, "ab\xe2\x82\xacz", 0 );
	ExpectBytes( "char: 3-byte literal does not fit, suffix dropped", cout8, 5, "ab\0\x7f\x7f" );

	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, 6, "ab\xe2\x82\xacz", 0 );
	ExpectBytes( "char: 3-byte literal fits, suffix dropped", cout8, 6, "ab\xe2\x82\xac\0" );

	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, 4, "%s1z", 1, "\xf0\x9f\x98\x80" );
	ExpectBytes( "char: 4-byte value does not fit, suffix dropped", cout8, 4, "" );

	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, 6, "%s1z", 1, "\xf0\x9f\x98\x80" );
	ExpectBytes( "char: 4-byte value fits with suffix", cout8, 6, "\xf0\x9f\x98\x80z" );

	printf( "Bounds (wchar_t):\n" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( wchar_t ) * 7, L"%s1%s2", 2, a, b );
	ExpectW( "7 wchar buffer truncates", out, L"AlphaB" );
	ExpectYes( "  byte 24 is NUL", ( (char *)out )[24] == 0 );
	ExpectYes( "  byte 28 (past buffer) untouched", ( (unsigned char *)out )[28] == 0x7F );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( wchar_t ), L"%s1", 1, a );
	ExpectW( "1 wchar buffer is empty", out, L"" );
	ExpectYes( "  byte 4 untouched", ( (unsigned char *)out )[4] == 0x7F );

	Poison( out, sizeof( out ) );
	loc->ConstructString( out, 0, L"%s1", 1, a );
	ExpectYes( "zero-byte buffer untouched", ( (unsigned char *)out )[0] == 0x7F );

	printf( "Varargs, positional (char):\n" );
	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, sizeof( cout8 ), "%s2 %s1", 2, "one", "two" );
	Expect( "char in order", cout8, "two one" );
	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, sizeof( cout8 ), "%s1% done", 1, "x" );
	Expect( "char literal percent", cout8, "x% done" );
	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, 5, "%s1%s2", 2, "abc", "def" );
	ExpectBytes( "char 5-byte buffer", cout8, 5, "abcd\0" );
	ExpectYes( "  byte 5 untouched", ( (unsigned char *)cout8 )[5] == 0x7F );

	// KeyValues overloads take the format string itself, not a token name.
	printf( "KeyValues, named variables (wchar_t):\n" );
	KeyValues *kv = new KeyValues( "vars" );
	kv->SetWString( "player", L"Chell" );
	kv->SetInt( "count", 42 );
	kv->SetString( "map", "sp_a1_intro1" );
	kv->SetString( "utf8", "caf\xc3\xa9" );
	kv->SetWString( "wide", L"\u0416" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%player% scored %count% on %map%", kv );
	ExpectW( "string, int, ascii values", out, L"Chell scored 42 on sp_a1_intro1" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%player% %player% 50%", kv );
	ExpectW( "repeated and literal percent", out, L"Chell Chell 50%" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%player% %unknown% %", kv );
	ExpectW( "unknown variable kept", out, L"Chell %unknown% %" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%s1 %player%", kv );
	ExpectW( "positional not used by KV path", out, L"%s1 Chell" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), L"%utf8% %wide%", kv );
	ExpectW( "UTF-8 string and unicode values", out, L"caf\u00e9 \u0416" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, 5 * (int)sizeof( wchar_t ), L"%utf8%z", kv );
	ExpectW( "wide truncation keeps prefix", out, L"caf\u00e9" );

	printf( "KeyValues, named variables (char):\n" );
	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, 6, "%utf8%z", kv );
	ExpectBytes( "char: named UTF-8 value cut at code point", cout8, 6, "caf\xc3\xa9\0" );
	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, 5, "%utf8%z", kv );
	ExpectBytes( "char: named value, code point does not fit", cout8, 5, "caf\0\x7f" );
	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, sizeof( cout8 ), "%map%/%count%/%player%", kv );
	Expect( "char values", cout8, "sp_a1_intro1/42/Chell" );
	Poison( cout8, sizeof( cout8 ) );
	loc->ConstructString( cout8, 8, "%map%", kv );
	ExpectBytes( "char 8-byte truncation", cout8, 8, "sp_a1_i\0" );

	printf( "KeyValues, token name lookup (wchar_t):\n" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), "Unlisted_Token", kv );
	ExpectW( "missing token falls back to name", out, L"Unlisted_Token" );

	printf( "Token lookup after AddString:\n" );
	loc->AddString( "Test_Named", (wchar_t *)L"Hello %player% (%count%)", "test" );
	loc->ConstructString( out, sizeof( out ), "#Test_Named", kv );
	ExpectW( "token-name overload substitutes values", out, L"Hello Chell (42)" );
	loc->ConstructString( out, sizeof( out ), loc->FindIndex( "Test_Named" ), kv );
	ExpectW( "index overload substitutes values", out, L"Hello Chell (42)" );
	kv->deleteThis();

	loc->AddString( "Test_Token", (wchar_t *)L"Hello %s1", "test" );
	loc->AddString( "Test_Other", (wchar_t *)L"\u00c9t\u00e9", "test" );
	ExpectW( "Find", loc->Find( "Test_Token" ), L"Hello %s1" );
	ExpectW( "Find without #", loc->Find( "#test_token" ), L"Hello %s1" );
	Expect( "FindAsUTF8 non-ASCII", std::string( loc->FindAsUTF8( "Test_Other" ) ), "\xc3\x89t\xc3\xa9" );
	LocalizeStringIndex_t idx = loc->FindIndex( "Test_Token" );
	ExpectYes( "FindIndex valid", idx != LOCALIZE_INVALID_STRING_INDEX );
	Expect( "FindIndex name", std::string( loc->GetNameByIndex( idx ) ? loc->GetNameByIndex( idx ) : "" ), "Test_Token" );
	ExpectW( "GetValueByIndex", loc->GetValueByIndex( idx ), L"Hello %s1" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), idx, (KeyValues *)NULL );
	ExpectW( "index overload with KeyValues", out, L"Hello %s1" );
	Poison( out, sizeof( out ) );
	loc->ConstructString( out, sizeof( out ), "Test_Token", (KeyValues *)NULL );
	ExpectW( "token-name overload with KeyValues", out, L"Hello %s1" );
	ExpectYes( "unknown FindIndex", loc->FindIndex( "Test_Missing" ) == LOCALIZE_INVALID_STRING_INDEX );

	printf( "%s: %d failure(s)\n", g_Failures ? "FAILED" : "OK", g_Failures );
	return g_Failures;
}
