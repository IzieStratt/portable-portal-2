#pragma once
#include "recomp_types.h"
struct pm_function {
	uint32_t va;
	void ( *call )( void );
};
extern const struct pm_function pm_functions[];
extern const unsigned pm_function_count;
extern const uint32_t pm_image[];
void pm_import( uint32_t va );

static inline RecompXmm pm_cvtdq2ps( RecompXmm s )
{
	RecompXmm r;
	for ( int i = 0; i < 4; i++ )
		r.f[i] = (float)s.i[i];
	return r;
}
static inline RecompXmm pm_cvtps2pd( RecompXmm s )
{
	RecompXmm r;
	r.d[0] = s.f[0];
	r.d[1] = s.f[1];
	return r;
}
static inline RecompXmm pm_cvtpd2ps( RecompXmm s )
{
	RecompXmm r;
	r.f[0] = (float)s.d[0];
	r.f[1] = (float)s.d[1];
	r.u[2] = r.u[3] = 0;
	return r;
}
static inline RecompXmm pm_cvtdq2pd( RecompXmm s )
{
	RecompXmm r;
	r.d[0] = s.i[0];
	r.d[1] = s.i[1];
	return r;
}
