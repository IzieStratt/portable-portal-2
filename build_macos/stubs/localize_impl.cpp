// Working 64-bit ARM64 ILocalize (Localize_001) implementation for Portal 2 macOS.
#include "localize/ilocalize.h"
#include "tier1/tier1.h"
#include "tier2/tier2.h"
#include "tier1/interface.h"
#include "tier1/utlvector.h"
#include "tier1/utlstring.h"
#include "tier1/strtools.h"
#include "filesystem.h"
#include <wchar.h>
#include <string>
#include <vector>
#include <unordered_map>
#include "../../compat/stand_in.h"

// visual c++ 2010 lacks it
#ifndef va_copy
#define va_copy( to, from ) ( ( to ) = ( from ) )
#endif

struct LocEntry
{
	std::string name;
	std::wstring value;
	std::string utf8;
	std::string filename;
};

class CLocalize : public CTier2AppSystem<ILocalize>
{
	std::vector<LocEntry> m_Entries;
	std::unordered_map<std::string, uint32> m_Map;
	std::vector<std::string> m_Files;
	std::wstring m_EmptyW;

	static std::string NormKey( const char *k )
	{
		if ( !k ) return "";
		if ( k[0] == '#' ) ++k;
		std::string s( k );
		for ( size_t i = 0; i < s.size(); ++i )
			if ( s[i] >= 'A' && s[i] <= 'Z' ) s[i] = s[i] - 'A' + 'a';
		return s;
	}

	static std::wstring Utf8ToW( const char *s )
	{
		if ( !s ) return L"";
		int len = (int)strlen( s ) + 1;
		std::wstring out( len, 0 );
		V_UTF8ToUnicode( s, &out[0], len * sizeof( wchar_t ) );
		out.resize( wcslen( out.c_str() ) );
		return out;
	}

	static std::string WToUtf8( const wchar_t *w )
	{
		if ( !w ) return "";
		int len = (int)wcslen( w ) * 4 + 4;
		std::string out( len, 0 );
		V_UnicodeToUTF8( w, &out[0], len );
		out.resize( strlen( out.c_str() ) );
		return out;
	}

public:
	virtual bool AddFile( const char *fileName, const char *pPathID = NULL, bool bIncludeFallbackSearchPaths = false )
	{
		if ( !fileName || !g_pFullFileSystem ) return false;
		std::string resolved( fileName );
		size_t pos = resolved.find( "%language%" );
		if ( pos != std::string::npos )
		{
			STAND_IN( "languages" );
			resolved.replace( pos, 10, "english" );
		}
		fileName = resolved.c_str();
		m_Files.push_back( fileName );
		CUtlBuffer buf;
		if ( !g_pFullFileSystem->ReadFile( fileName, pPathID, buf ) )
		{
			for ( size_t i = 0; i < resolved.size(); ++i )
			{
				if ( resolved[i] >= 'A' && resolved[i] <= 'Z' ) resolved[i] = resolved[i] - 'A' + 'a';
				else if ( resolved[i] == '\\' ) resolved[i] = '/';
			}
			fileName = resolved.c_str();
			if ( !g_pFullFileSystem->ReadFile( fileName, pPathID, buf ) )
				return false;
		}
		const unsigned char *data = (const unsigned char *)buf.Base();
		int sz = buf.TellPut();
		std::string utf8;
		if ( sz >= 2 && data[0] == 0xFF && data[1] == 0xFE )
		{
			// UTF-16LE
			int nchars = ( sz - 2 ) / 2;
			std::wstring w( nchars + 1, 0 );
			for ( int i = 0; i < nchars; ++i )
				w[i] = (wchar_t)( data[2 + i*2] | ( data[2 + i*2 + 1] << 8 ) );
			utf8 = WToUtf8( w.c_str() );
		}
		else if ( sz >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF )
		{
			utf8.assign( (const char *)data + 3, sz - 3 );
		}
		else
		{
			utf8.assign( (const char *)data, sz );
		}

		KeyValues *kv = new KeyValues( "lang" );
		// Retail reads these files with ReadUnicodeToken() (public/unicodefilehelpers.cpp),
		// which turns \n and \" inside quoted tokens into the characters themselves. Without
		// this, dialog text like Portal2UI_LoadLastSaveConfMsg shows a literal backslash-n.
		kv->UsesEscapeSequences( true );
		if ( kv->LoadFromBuffer( fileName, utf8.c_str() ) )
		{
			KeyValues *tokens = kv->FindKey( "Tokens" );
			if ( tokens )
			{
				for ( KeyValues *sub = tokens->GetFirstSubKey(); sub; sub = sub->GetNextKey() )
				{
					std::wstring val = Utf8ToW( sub->GetString() );
					AddString( sub->GetName(), (wchar_t *)val.c_str(), fileName );
				}
			}
		}
		kv->deleteThis();
		return true;
	}

	virtual void RemoveAll() { m_Entries.clear(); m_Map.clear(); m_Files.clear(); }

	virtual wchar_t *Find( const char *tokenName )
	{
		if ( !tokenName ) return NULL;
		auto it = m_Map.find( NormKey( tokenName ) );
		if ( it == m_Map.end() ) return NULL;
		return (wchar_t *)m_Entries[it->second].value.c_str();
	}

	virtual const wchar_t *FindSafe( const char *tokenName )
	{
		wchar_t *w = Find( tokenName );
		if ( w ) return w;
		static std::wstring s_fallback;
		s_fallback = Utf8ToW( tokenName ? tokenName : "" );
		return s_fallback.c_str();
	}

	virtual int ConvertANSIToUnicode( const char *ansi, wchar_t *unicode, int unicodeBufferSizeInBytes )
	{
		if ( !unicode || unicodeBufferSizeInBytes <= 0 ) return 0;
		return V_UTF8ToUnicode( ansi ? ansi : "", unicode, unicodeBufferSizeInBytes ) / (int)sizeof( wchar_t );
	}

	virtual int ConvertUnicodeToANSI( const wchar_t *unicode, char *ansi, int ansiBufferSize )
	{
		if ( !ansi || ansiBufferSize <= 0 ) return 0;
		return V_UnicodeToUTF8( unicode ? unicode : L"", ansi, ansiBufferSize );
	}

	virtual LocalizeStringIndex_t FindIndex( const char *tokenName )
	{
		if ( !tokenName ) return LOCALIZE_INVALID_STRING_INDEX;
		auto it = m_Map.find( NormKey( tokenName ) );
		return it == m_Map.end() ? LOCALIZE_INVALID_STRING_INDEX : it->second;
	}

	virtual const char *GetNameByIndex( LocalizeStringIndex_t index )
	{
		return index < m_Entries.size() ? m_Entries[index].name.c_str() : NULL;
	}

	virtual wchar_t *GetValueByIndex( LocalizeStringIndex_t index )
	{
		return index < m_Entries.size() ? (wchar_t *)m_Entries[index].value.c_str() : NULL;
	}

	virtual LocalizeStringIndex_t GetFirstStringIndex() { return m_Entries.empty() ? LOCALIZE_INVALID_STRING_INDEX : 0; }
	virtual LocalizeStringIndex_t GetNextStringIndex( LocalizeStringIndex_t index )
	{
		return ( index + 1 < m_Entries.size() ) ? ( index + 1 ) : LOCALIZE_INVALID_STRING_INDEX;
	}

	virtual void AddString( const char *tokenName, wchar_t *unicodeString, const char *fileName )
	{
		if ( !tokenName ) return;
		std::string key = NormKey( tokenName );
		auto it = m_Map.find( key );
		if ( it != m_Map.end() )
		{
			m_Entries[it->second].value = unicodeString ? unicodeString : L"";
			m_Entries[it->second].utf8 = WToUtf8( m_Entries[it->second].value.c_str() );
			return;
		}
		LocEntry e;
		e.name = tokenName;
		e.value = unicodeString ? unicodeString : L"";
		e.utf8 = WToUtf8( e.value.c_str() );
		e.filename = fileName ? fileName : "";
		uint32 idx = (uint32)m_Entries.size();
		m_Entries.push_back( e );
		m_Map[key] = idx;
	}

	virtual void SetValueByIndex( LocalizeStringIndex_t index, wchar_t *newValue )
	{
		if ( index < m_Entries.size() )
		{
			m_Entries[index].value = newValue ? newValue : L"";
			m_Entries[index].utf8 = WToUtf8( m_Entries[index].value.c_str() );
		}
	}

	virtual bool SaveToFile( const char * ) { return false; }
	virtual int GetLocalizationFileCount() { return (int)m_Files.size(); }
	virtual const char *GetLocalizationFileName( int index ) { return ( index >= 0 && index < (int)m_Files.size() ) ? m_Files[index].c_str() : ""; }
	virtual const char *GetFileNameByIndex( LocalizeStringIndex_t index ) { return index < m_Entries.size() ? m_Entries[index].filename.c_str() : ""; }
	virtual void ReloadLocalizationFiles() {}

	virtual void ConstructString( wchar_t *out, int outBytes, const char *tokenName, KeyValues *kv )
	{
		const wchar_t *fmt = FindSafe( tokenName );
		ConstructStringKeyValuesInternal( out, outBytes, fmt, kv );
	}

	virtual void ConstructString( wchar_t *out, int outBytes, LocalizeStringIndex_t idx, KeyValues *kv )
	{
		const wchar_t *fmt = GetValueByIndex( idx );
		ConstructStringKeyValuesInternal( out, outBytes, fmt ? fmt : L"", kv );
	}

	virtual void SetTextQuery( ILocalizeTextQuery * ) {}
	virtual void InstallChangeCallback( ILocalizationChangeCallback * ) {}
	virtual void RemoveChangeCallback( ILocalizationChangeCallback * ) {}
	virtual wchar_t *GetAsianFrequencySequence( const char * ) { return (wchar_t *)L""; }

	virtual const char *FindAsUTF8( const char *pchTokenName )
	{
		if ( !pchTokenName ) return "";
		auto it = m_Map.find( NormKey( pchTokenName ) );
		if ( it == m_Map.end() ) return pchTokenName;
		return m_Entries[it->second].utf8.c_str();
	}

protected:
	// Replacement formatting (no original ILocalize source exists in this tree).
	//   varargs:   %sN inserts the N-th string argument (N = 1..9); arguments are strings only
	//   KeyValues: %name% inserts the named value (string, integer or unicode)
	// "%%" is a literal percent. Any other "%" sequence is copied literally, including a lone
	// "%s" and "%dN", which is not supported. Output is truncated to whole UTF-8 code points (char)
	// or code units (wchar_t) that fit with the NUL, so it is always a prefix of the full text.
	// No printf-family function sees game data.

	// Copy malformed bytes individually, without looking past the string terminator.
	static int Utf8Length( const char *p )
	{
		const unsigned char c = (unsigned char)*p;
		const int n = ( c >= 0xC2 && c < 0xE0 ) ? 2 :
			( c >= 0xE0 && c < 0xF0 ) ? 3 : ( c >= 0xF0 && c < 0xF5 ) ? 4 : 1;
		for ( int i = 1; i < n; ++i )
			if ( ( (unsigned char)p[i] & 0xC0 ) != 0x80 ) return 1;
		return n;
	}

	struct TextSink
	{
		char *pOut;
		int nOutBytes;
		int nUsedBytes;
		bool bFull;		// latched once a code point does not fit; nothing later may be appended

		TextSink( char *p, int n ) : pOut( p ), nOutBytes( n ), nUsedBytes( 0 ), bFull( false ) { Terminate(); }

		void Terminate() { if ( pOut && nUsedBytes < nOutBytes ) pOut[nUsedBytes] = 0; }

		// Copies a NUL-terminated UTF-8 string one whole code point at a time.
		void Put( const char *s )
		{
			for ( ; s && *s; )
			{
				const int n = Utf8Length( s );
				PutUnit( s, n );
				s += n;
			}
		}

		void PutUnit( const char *pBytes, int nBytes )
		{
			if ( bFull || !pOut ) return;
			if ( nUsedBytes + nBytes >= nOutBytes ) { bFull = true; return; }
			char *pDst = pOut + nUsedBytes;
			memcpy( pDst, pBytes, nBytes );
			nUsedBytes += nBytes;
			Terminate();
		}
	};

	struct WideSink
	{
		wchar_t *pOut;
		int nUnits;
		int nUsedUnits;

		WideSink( wchar_t *p, int nOutBytes ) : pOut( p ), nUnits( nOutBytes / (int)sizeof( wchar_t ) ), nUsedUnits( 0 ) { Terminate(); }

		void Terminate() { if ( pOut && nUsedUnits < nUnits ) pOut[nUsedUnits] = 0; }

		void Put( const wchar_t *s )
		{
			for ( ; s && *s; ++s ) PutUnit( s, 1 );
		}

		void PutUnit( const wchar_t *p, int )
		{
			if ( !pOut || nUsedUnits + 1 >= nUnits ) return;
			pOut[nUsedUnits++] = *p;
			Terminate();
		}
	};

	// Appends the UTF-8 form of w through the file's WToUtf8 helper (SDK conversion, dynamic size).
	static void PutWideText( TextSink &sink, const wchar_t *w )
	{
		std::string utf8 = WToUtf8( w );
		sink.Put( utf8.c_str() );
	}

	// Literal copy for the scanner: a whole UTF-8 code point for char text, one unit for wchar_t.
	static int PutLiteral( TextSink &sink, const char *p ) { const int n = Utf8Length( p ); sink.PutUnit( p, n ); return n; }
	static int PutLiteral( WideSink &sink, const wchar_t *p ) { sink.PutUnit( p, 1 ); return 1; }

	// Shared scanner for "%sN": literal text is copied one code point (char) or unit (wchar_t) at a
	// time, and the scanner advances by exactly the units that copy consumed.
	template < typename T, typename Sink, typename FnString >
	static void Format( const T *fmt, Sink &sink, FnString OnString )
	{
		for ( const T *p = fmt; p && *p; )
		{
			if ( p[0] != '%' || !p[1] ) { p += PutLiteral( sink, p ); continue; }
			if ( p[1] == '%' ) { p += PutLiteral( sink, p ) + 1; continue; }
			if ( p[1] == 's' && p[2] >= '1' && p[2] <= '9' ) { OnString( p[2] - '0' ); p += 3; continue; }
			p += PutLiteral( sink, p );
		}
	}

	// Reads the N-th (1-based) string argument from a fresh copy of the caller's va_list, so
	// placeholders may appear out of order or repeat.
	static const void *StringArgAt( va_list args, int n, bool bWide )
	{
		va_list walk;
		va_copy( walk, args );
		for ( int i = 1; i < n; ++i ) { if ( bWide ) (void)va_arg( walk, const wchar_t * ); else (void)va_arg( walk, const void * ); }
		const void *p = bWide ? (const void *)va_arg( walk, const wchar_t * ) : va_arg( walk, const void * );
		va_end( walk );
		return p;
	}

	static void VArgs( char *out, int outBytes, const char *fmt, int nArgs, va_list args )
	{
		if ( !out || outBytes <= 0 ) return;
		TextSink sink( out, outBytes );
		Format( fmt, sink, [&]( int n ) {
			if ( n > nArgs ) { sink.Put( "%s" ); sink.PutUnit( &"0123456789"[n], 1 ); return; }
			sink.Put( (const char *)StringArgAt( args, n, false ) );
		} );
	}

	static void VArgs( wchar_t *out, int outBytes, const wchar_t *fmt, int nArgs, va_list args )
	{
		if ( !out || outBytes < (int)sizeof( wchar_t ) ) return;
		WideSink sink( out, outBytes );
		Format( fmt, sink, [&]( int n ) {
			if ( n > nArgs ) { sink.Put( L"%s" ); sink.PutUnit( &L"0123456789"[n], 1 ); return; }
			sink.Put( (const wchar_t *)StringArgAt( args, n, true ) );
		} );
	}

	// Named-variable scanner: "%name%" for [A-Za-z0-9_]+ names, "%%" for a literal percent.
	// Anything else, including unmatched names, is copied literally.
	template < typename T, typename Sink, typename FnName >
	static void FormatNames( const T *fmt, Sink &sink, FnName OnName )
	{
		for ( const T *p = fmt; p && *p; )
		{
			if ( p[0] != '%' ) { p += PutLiteral( sink, p ); continue; }
			if ( p[1] == '%' ) { p += PutLiteral( sink, p ) + 1; continue; }
			const T *pEnd = p + 1;
			while ( *pEnd && ( ( *pEnd >= 'a' && *pEnd <= 'z' ) || ( *pEnd >= 'A' && *pEnd <= 'Z' ) ||
			                   ( *pEnd >= '0' && *pEnd <= '9' ) || *pEnd == '_' ) )
				++pEnd;
			if ( pEnd != p + 1 && *pEnd == '%' )
			{
				OnName( p + 1, pEnd );
				p = pEnd + 1;
				continue;
			}
			p += PutLiteral( sink, p );
		}
	}

	static void KeyValuesText( char *out, int outBytes, const char *fmt, KeyValues *pVars )
	{
		if ( !out || outBytes <= 0 ) return;
		TextSink sink( out, outBytes );
		FormatNames( fmt, sink, [&]( const char *pName, const char *pEnd ) {
			std::string name( pName, pEnd - pName );
			KeyValues *pValue = pVars ? pVars->FindKey( name.c_str() ) : NULL;
			if ( !pValue )
			{
				sink.PutUnit( "%", 1 );
				sink.Put( name.c_str() );
				sink.PutUnit( "%", 1 );
			}
			else if ( pValue->GetDataType() == KeyValues::TYPE_WSTRING ) PutWideText( sink, pValue->GetWString() );
			else sink.Put( pValue->GetString() );
		} );
	}

	static void KeyValuesText( wchar_t *out, int outBytes, const wchar_t *fmt, KeyValues *pVars )
	{
		if ( !out || outBytes < (int)sizeof( wchar_t ) ) return;
		WideSink sink( out, outBytes );
		FormatNames( fmt, sink, [&]( const wchar_t *pName, const wchar_t *pEnd ) {
			std::string name;
			for ( const wchar_t *q = pName; q < pEnd; ++q ) name += (char)*q;
			KeyValues *pValue = pVars ? pVars->FindKey( name.c_str() ) : NULL;
			if ( !pValue )
			{
				sink.PutUnit( L"%", 1 );
				for ( const wchar_t *q = pName; q < pEnd; ++q ) sink.PutUnit( q, 1 );
				sink.PutUnit( L"%", 1 );
			}
			else if ( pValue->GetDataType() == KeyValues::TYPE_WSTRING ) sink.Put( pValue->GetWString() );
			else sink.Put( Utf8ToW( pValue->GetString() ).c_str() );
		} );
	}

	virtual void ConstructStringVArgsInternal( char *out, int outBytes, const char *fmt, int nArgs, va_list args )
	{
		VArgs( out, outBytes, fmt, nArgs, args );
	}
	virtual void ConstructStringVArgsInternal( wchar_t *out, int outBytes, const wchar_t *fmt, int nArgs, va_list args )
	{
		VArgs( out, outBytes, fmt, nArgs, args );
	}
	virtual void ConstructStringKeyValuesInternal( char *out, int outBytes, const char *fmt, KeyValues *pVars )
	{
		KeyValuesText( out, outBytes, fmt, pVars );
	}
	virtual void ConstructStringKeyValuesInternal( wchar_t *out, int outBytes, const wchar_t *fmt, KeyValues *pVars )
	{
		KeyValuesText( out, outBytes, fmt, pVars );
	}
};

static CLocalize g_Localize;
EXPOSE_SINGLE_INTERFACE_GLOBALVAR( CLocalize, ILocalize, LOCALIZE_INTERFACE_VERSION, g_Localize );
