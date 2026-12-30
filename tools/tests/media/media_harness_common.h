// Shared helpers for the media verification harnesses (bik_harness.cpp,
// vaudio_harness.cpp). See run_media_tests.py for how to run everything.
//
// Both harnesses load the *built* replacement dylib under test
// (build_macos/game/bin/valve_avi.dylib or vaudio_miles.dylib) through its
// public CreateInterface factory, exactly as the engine does, and drive the
// published interface (IBik / IVAudio). No decoder logic is reimplemented
// here; the only stand-ins are the host services the engine normally
// supplies (filesystem path resolution, procedural textures), which are
// required to create a Bink material at all.
#ifndef MEDIA_HARNESS_COMMON_H
#define MEDIA_HARNESS_COMMON_H

#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "tier1/interface.h"

// Resolve the CreateInterface factory exported by a Valve dylib.
typedef CreateInterfaceFn (*GetFactoryFn)();
static inline CreateInterfaceFn LoadFactory( const char *pDylibPath, void **ppHandle )
{
	void *h = dlopen( pDylibPath, RTLD_NOW | RTLD_GLOBAL );
	if ( !h )
	{
		fprintf( stderr, "dlopen(%s) failed: %s\n", pDylibPath, dlerror() );
		return NULL;
	}
	if ( ppHandle )
		*ppHandle = h;
	GetFactoryFn getFactory = (GetFactoryFn)dlsym( h, "GetFactory" );
	if ( getFactory )
		return getFactory();
	return (CreateInterfaceFn)dlsym( h, "CreateInterface" );
}

static inline void WritePPM( const char *pPath, const unsigned char *pBGRA, int nWidth, int nHeight )
{
	FILE *f = fopen( pPath, "wb" );
	if ( !f )
		return;
	fprintf( f, "P6\n%d %d\n255\n", nWidth, nHeight );
	for ( int y = 0; y < nHeight; ++y )
	{
		for ( int x = 0; x < nWidth; ++x )
		{
			const unsigned char *px = pBGRA + ( (size_t)y * nWidth + x ) * 4;
			unsigned char rgb[3] = { px[2], px[1], px[0] };
			fwrite( rgb, 1, 3, f );
		}
	}
	fclose( f );
}

static inline void FrameStats( const unsigned char *pBGRA, int nWidth, int nHeight,
	double *pMeanR, double *pMeanG, double *pMeanB, double *pMeanA )
{
	double r = 0, g = 0, b = 0, a = 0;
	size_t n = (size_t)nWidth * (size_t)nHeight;
	for ( size_t i = 0; i < n; ++i )
	{
		b += pBGRA[i * 4 + 0];
		g += pBGRA[i * 4 + 1];
		r += pBGRA[i * 4 + 2];
		a += pBGRA[i * 4 + 3];
	}
	if ( n == 0 )
		n = 1;
	*pMeanR = r / (double)n;
	*pMeanG = g / (double)n;
	*pMeanB = b / (double)n;
	*pMeanA = a / (double)n;
}

#endif // MEDIA_HARNESS_COMMON_H
