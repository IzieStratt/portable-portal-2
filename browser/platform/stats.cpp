// prints every 5 seconds how fast the game runs and what it draws

#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <malloc.h>
#include <algorithm>
#include <emscripten.h>
#include <emscripten/heap.h>
#include "gl.h"
#include "stats.h"

static struct { double m_flTime; int m_nTimes; } s_Waits[WAIT_COUNT];
static int s_nDepth;

static pthread_t s_Game;
static bool IsGameThread() { return pthread_self() == s_Game; }

CWait::CWait( Wait_t kind ) : m_kind( kind ), m_flStart( 0 )
{
	if ( IsGameThread() && !s_nDepth++ )
		m_flStart = emscripten_get_now();
}

CWait::~CWait()
{
	if ( !IsGameThread() )
		return;
	s_nDepth--;
	if ( m_flStart )
	{
		s_Waits[m_kind].m_flTime += emscripten_get_now() - m_flStart;
		s_Waits[m_kind].m_nTimes++;
	}
}

// says what a frame that anyone would notice waited for. the rest of its time went to the game's own work
static void ReportSlowFrame( double length, double pageWait )
{
	static size_t s_nHeap;
	size_t heap = emscripten_get_heap_size();
	if ( length > 50 )
	{
		static const char *s_pNames[WAIT_COUNT] = { "shaders", "textures", "buffers", "reads", "writes", "queries", "locks" };
		char text[400];
		int n = snprintf( text, sizeof( text ), "SLOW frame of %.0f ms. waits for the page %.0f", length, pageWait );
		for ( int i = 0; i < WAIT_COUNT; i++ )
		{
			if ( s_Waits[i].m_nTimes )
				n += snprintf( text + n, sizeof( text ) - n, ", %s %.0f (%d)", s_pNames[i], s_Waits[i].m_flTime, s_Waits[i].m_nTimes );
		}
		if ( heap != s_nHeap )
			snprintf( text + n, sizeof( text ) - n, ", memory grew by %d MB", (int)( ( heap - s_nHeap ) >> 20 ) );
		puts( text );
	}
	s_nHeap = heap;
	memset( s_Waits, 0, sizeof( s_Waits ) );
}

void Stats_FrameEnd()
{
	s_Game = pthread_self();
	static double start = emscripten_get_now();
	static double last = start;
	GLStats_t &stats = g_GLStats;
	stats.m_nFrames++;
	double now = emscripten_get_now(), elapsed = now - start;
	stats.m_flLongestFrame = std::max( stats.m_flLongestFrame, now - last );
	static double s_flWait;
	ReportSlowFrame( now - last, stats.m_flWait - s_flWait );
	s_flWait = stats.m_flWait;
	last = now;
	if ( elapsed < 5000 )
		return;
	int n = stats.m_nFrames;
	printf( "STATS %.1f fps, %.2f ms of work a frame, longest frame %.0f ms. per frame: %d draws, %d triangles, %.1f encoding switches, %d shader decodes. "
		"in all: %d shaders, %d programs, %d used after %.0f ms of waiting (%.0f at most), %d still compiling, %d draws skipped, textures %d MB, buffers %d MB, memory in use %d MB, heap %d MB\n",
		n * 1000 / elapsed, ( elapsed - stats.m_flWait ) / n, stats.m_flLongestFrame, stats.m_nDraws / n, (int)( stats.m_nIndices / 3 / n ),
		(double)stats.m_nEncodingSwitches / n, stats.m_nShaderDecodes / n, stats.m_nShaders, stats.m_nCompiled, stats.m_nPrograms, stats.m_flPrograms, stats.m_flLongestProgram, ProgramsUnderway(), stats.m_nSkipped,
		(int)( stats.m_nTextureBytes >> 20 ), (int)( stats.m_nBufferBytes >> 20 ),
		(int)( (unsigned)mallinfo().uordblks >> 20 ), (int)( emscripten_get_heap_size() >> 20 ) );
	printf( "TIMES per frame, ms: draw %.2f (prepare %.2f), copy %.2f (%d a frame), encoding switch %.2f, blit %.2f, framebuffer %.2f\n",
		stats.m_flTimes[T_DRAW] / n, stats.m_flTimes[T_PREPARE] / n, stats.m_flTimes[T_COPY] / n, stats.m_nCopies / n,
		stats.m_flTimes[T_SWITCH] / n, stats.m_flTimes[T_BLIT] / n, stats.m_flTimes[T_FBO] / n );
	memset( stats.m_flTimes, 0, sizeof( stats.m_flTimes ) );
	stats.m_nCopies = 0;
	stats.m_nFrames = stats.m_nDraws = stats.m_nEncodingSwitches = stats.m_nShaderDecodes = 0;
	stats.m_nIndices = 0;
	s_flWait = stats.m_flWait = stats.m_flLongestFrame = 0;
	start = last = emscripten_get_now();
}
