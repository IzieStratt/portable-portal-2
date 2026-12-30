#ifndef COMPAT_ARM_XMMINTRIN_H
#define COMPAT_ARM_XMMINTRIN_H

// sse returns the second input when either is nan, plain neon min and max do not
#define SSE2NEON_PRECISE_MINMAX 1
// SSE2NEON_PRECISE_SQRT stays off because on arm64 it replaces the exact square root with an estimate
#include "../../thirdparty/sse2neon/sse2neon.h"

#ifdef __arm__
// 32-bit neon can only estimate these, the scalar fpu rounds them like sse
static inline __m128 compat_div_ps( __m128 a, __m128 b )
{
	return a / b;
}
static inline __m128 compat_sqrt_ps( __m128 a )
{
	for ( int i = 0; i < 4; i++ )
		a[i] = __builtin_sqrtf( a[i] );
	return a;
}
static inline __m128 compat_sqrt_ss( __m128 a )
{
	a[0] = __builtin_sqrtf( a[0] );
	return a;
}
#define _mm_div_ps compat_div_ps
#define _mm_sqrt_ps compat_sqrt_ps
#define _mm_sqrt_ss compat_sqrt_ss
#endif

#endif
