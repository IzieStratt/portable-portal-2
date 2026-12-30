// c library functions with the results of the visual c++ runtime, linked into every module through tier1

#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <locale.h>
#include <stddef.h>
#include <stdlib.h>
#include <wchar.h>
#ifdef __APPLE__
#include <xlocale.h>
#endif

typedef int ( *Compare_t )( const void *, const void * );

static void Swap( char *a, char *b, size_t width )
{
	if ( a == b )
		return;

	while ( width-- )
	{
		char tmp = *a;
		*a++ = *b;
		*b++ = tmp;
	}
}

static void SortRange( char *lo, char *hi, size_t width, Compare_t comp )
{
	while ( lo < hi )
	{
		size_t count = ( hi - lo ) / width + 1;
		if ( count <= 8 )
		{
			for ( ; hi > lo; hi -= width )
			{
				char *max = lo;
				for ( char *p = lo + width; p <= hi; p += width )
				{
					if ( comp( p, max ) > 0 )
						max = p;
				}
				Swap( max, hi, width );
			}
			return;
		}

		char *mid = lo + ( count / 2 ) * width;
		if ( comp( lo, mid ) > 0 )
			Swap( lo, mid, width );
		if ( comp( lo, hi ) > 0 )
			Swap( lo, hi, width );
		if ( comp( mid, hi ) > 0 )
			Swap( mid, hi, width );

		char *left = lo;
		char *right = hi;
		for ( ;; )
		{
			do
			{
				left += width;
			} while ( left <= hi && ( left == mid || comp( left, mid ) <= 0 ) );

			do
			{
				right -= width;
			} while ( right > mid && comp( right, mid ) > 0 );

			if ( right < left )
				break;

			Swap( left, right, width );
			if ( mid == right )
				mid = left;
		}

		right += width;
		do
		{
			right -= width;
		} while ( right > lo && ( right == mid || comp( right, mid ) == 0 ) );

		if ( right - lo >= hi - left )
		{
			SortRange( left, hi, width, comp );
			hi = right;
		}
		else
		{
			SortRange( lo, right, width, comp );
			lo = left;
		}
	}
}

// orders equal elements like msvc
extern "C" void qsort( void *base, size_t num, size_t width, Compare_t comp )
{
	if ( num > 1 )
		SortRange( (char *)base, (char *)base + width * ( num - 1 ), width, comp );
}

// rejects the hex, inf and nan that c99 accepts
extern "C" double strtod( const char *str, char **end )
{
	static locale_t s_CLocale = newlocale( LC_ALL_MASK, "C", (locale_t)0 );

	const char *p = str;
	while ( isspace( (unsigned char)*p ) )
		p++;
	if ( *p == '+' || *p == '-' )
		p++;

	bool bHex = p[0] == '0' && ( p[1] == 'x' || p[1] == 'X' );
	if ( bHex || isalpha( (unsigned char)*p ) )
	{
		if ( end )
			*end = (char *)( bHex ? p + 1 : str );
		return 0.0;
	}
	return strtod_l( str, end, s_CLocale );
}

extern "C" double atof( const char *str )
{
	return strtod( str, NULL );
}

static unsigned int ParseInteger( const char *str, char **end, int base, unsigned int maxPositive, unsigned int maxNegative )
{
	const char *p = str;
	while ( isspace( (unsigned char)*p ) )
		p++;
	bool bNegative = *p == '-';
	if ( *p == '+' || *p == '-' )
		p++;

	bool bHex = p[0] == '0' && ( p[1] == 'x' || p[1] == 'X' );
	if ( base == 0 )
		base = bHex ? 16 : *p == '0' ? 8 : 10;
	if ( base == 16 && bHex )
		p += 2;

	const char *digits = p;
	unsigned int limit = bNegative ? maxNegative : maxPositive;
	unsigned long long value = 0;
	for ( ;; p++ )
	{
		int digit = *p >= '0' && *p <= '9' ? *p - '0' : *p >= 'a' && *p <= 'z' ? *p - 'a' + 10 : *p >= 'A' && *p <= 'Z' ? *p - 'A' + 10 : base;
		if ( digit >= base )
			break;
		value = value * base + digit;
		if ( value > limit )
		{
			errno = ERANGE;
			value = limit;
		}
	}
	if ( end )
		*end = (char *)( p == digits ? str : p );
	return bNegative ? 0 - (unsigned int)value : (unsigned int)value;
}

// long has 32 bits in visual c++
extern "C" long strtol( const char *str, char **end, int base )
{
	return (int)ParseInteger( str, end, base, INT_MAX, 0x80000000 );
}

extern "C" unsigned long strtoul( const char *str, char **end, int base )
{
	return ParseInteger( str, end, base, UINT_MAX, UINT_MAX );
}

extern "C" int atoi( const char *str )
{
	return strtol( str, NULL, 10 );
}

// valve's windows code converts utf-8 in every locale
static locale_t UseUTF8()
{
#ifdef __APPLE__
	static locale_t s_UTF8 = newlocale( LC_CTYPE_MASK, "en_US.UTF-8", (locale_t)0 );
#else
	static locale_t s_UTF8 = newlocale( LC_CTYPE_MASK, "C.UTF-8", (locale_t)0 );
#endif
	return uselocale( s_UTF8 );
}

extern "C" size_t mbstowcs( wchar_t *dest, const char *src, size_t count )
{
	locale_t previous = UseUTF8();
	mbstate_t state = {};
	size_t length = mbsrtowcs( dest, &src, count, &state );
	uselocale( previous );
	return length;
}

extern "C" size_t wcstombs( char *dest, const wchar_t *src, size_t count )
{
	locale_t previous = UseUTF8();
	mbstate_t state = {};
	size_t length = wcsrtombs( dest, &src, count, &state );
	uselocale( previous );
	return length;
}
