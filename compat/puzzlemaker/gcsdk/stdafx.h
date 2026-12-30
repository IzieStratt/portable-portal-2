// what gcsdk/steamextra/rtime.cpp needs from gcsdk, which needs protobuf
#pragma once
#include "tier0/platform.h"
#include "tier0/dbg.h"
#include "tier1/strtools.h"
#include "steam/steamtypes.h"
#include "../../../gcsdk/steamextra/tier0/t0constants.h"

#ifdef _MSC_VER
// microsoft's current time.h has only these names
#define timezone _timezone
#define daylight _daylight
#endif

#define DbgVerify( x ) ( x )
#define EmitInfo( system, console, log, ... ) Msg( __VA_ARGS__ )
inline int GetCchTempTextBuffer() { return 256; }
inline char *GetPchTempTextBuffer()
{
	static char s_text[8][256];
	static int s_nNext;
	return s_text[s_nNext++ % 8];
}
