#pragma once
#include_next <xmmintrin.h>
#include <emmintrin.h>

// emscripten has no 64-bit mmx values
static __inline__ __m64 _mm_cvttps_pi32( __m128 a )
{
	__m64 low;
	wasm_v128_store64_lane( &low, (v128_t)_mm_cvttps_epi32( a ), 0 );
	return low;
}
#define _mm_empty() ( (void)0 )
