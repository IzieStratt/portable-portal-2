// plays the engine's sound in place of sdl, whose browser driver calls the engine on the page's own thread and reads
// the sample rate on the wrong one. here a thread asks the engine for sound, adds the sound of the movies, and speaker.js
// plays it from this memory

#include <stdlib.h>
#include <algorithm>
#include <atomic>
#include <map>
#include <mutex>
#include <thread>
#include <SDL.h>
#include <emscripten/threading.h>

enum { BLOCK = 512, RING = 2048, CHANNELS = 2 };
// the engine's device. sdl starts at 2 as well
enum { ENGINE = 2 };
// what speaker.js says about the browser: it plays nothing before the first click or key, and a hidden page stands still
enum { BLOCKED, PLAYING, HIDDEN };

static int16_t s_Ring[RING * CHANNELS];
// both count frames since the start
static std::atomic< uint32_t > s_nWritten, s_nPlayed;
static std::atomic< uint32_t > s_nBrowser;
// how far the engine may run ahead of the browser, in frames. the page can lower it to cut the delay of the sound
static std::atomic< uint32_t > s_nPrefill = RING - BLOCK;
static std::atomic< bool > s_bPaused, s_bClosed;
static SDL_AudioSpec s_Spec;
static std::thread s_Thread;

// movies queue their sound. these are their devices
struct Movie_t
{
	SDL_AudioStream *pStream;
	bool bPaused;
};
static std::mutex s_MovieLock;
static std::map< SDL_AudioDeviceID, Movie_t > s_Movies;

extern "C" void Speaker_Open( int16_t *pRing, int frames, std::atomic< uint32_t > *pWritten, std::atomic< uint32_t > *pPlayed, std::atomic< uint32_t > *pBrowser, std::atomic< uint32_t > *pPrefill, int rate );
extern "C" void Speaker_Close();

// when a frame takes longer than the engine mixes ahead, the sound breaks off, and starts again in the middle of a wave.
// both would click, so the last sample fades out into the silence and what follows it fades in
static void SmoothGap( int16_t *pBlock )
{
	const int FADE = 128, LOUD = 100, SHORTEST = 8;
	static int16_t s_From[CHANNELS], s_Last[CHANNELS];
	static int s_nOut, s_nIn = FADE;
	static bool s_bSilent = true;
	int zeros = 0;
	bool bGapStarts[BLOCK];
	for ( int i = BLOCK; i--; )
	{
		zeros = pBlock[i * CHANNELS] || pBlock[i * CHANNELS + 1] ? 0 : zeros + 1;
		bGapStarts[i] = zeros >= SHORTEST;
	}
	for ( int i = 0; i < BLOCK; i++ )
	{
		int16_t *pFrame = &pBlock[i * CHANNELS];
		if ( pFrame[0] || pFrame[1] )
			s_bSilent = false;
		else if ( !s_bSilent && bGapStarts[i] )
		{
			s_bSilent = true;
			if ( abs( s_Last[0] ) > LOUD || abs( s_Last[1] ) > LOUD )
			{
				std::copy_n( s_Last, CHANNELS, s_From );
				s_nOut = FADE;
				s_nIn = 0;
			}
		}
		for ( int c = 0; c < CHANNELS; c++ )
			s_Last[c] = pFrame[c] = ( pFrame[c] * s_nIn + s_From[c] * s_nOut ) / FADE;
		s_nOut = std::max( 0, s_nOut - 1 );
		if ( !s_bSilent )
			s_nIn = std::min( FADE, s_nIn + 1 );
	}
}

static void AddMovies( int16_t *pBlock )
{
	std::lock_guard< std::mutex > lock( s_MovieLock );
	for ( auto &[ id, movie ] : s_Movies )
	{
		int16_t samples[BLOCK * CHANNELS];
		int bytes = movie.bPaused ? 0 : SDL_AudioStreamGet( movie.pStream, samples, sizeof( samples ) );
		for ( int i = 0; i < bytes / int( sizeof( int16_t ) ); i++ )
			pBlock[i] = std::clamp( pBlock[i] + samples[i], -32768, 32767 );
	}
}

static void Feed()
{
	const double flBlock = BLOCK * 1000.0 / s_Spec.freq;
	while ( !s_bClosed )
	{
		uint32_t browser = s_nBrowser, played = s_nPlayed;
		if ( browser == HIDDEN )
		{
			emscripten_futex_wait( &s_nBrowser, browser, flBlock );
			continue;
		}
		if ( int( s_nWritten - played ) > int( s_nPrefill ) )
		{
			// time goes on without the browser, so sounds do not pile up until the first click
			if ( emscripten_futex_wait( &s_nPlayed, played, flBlock ) == -ETIMEDOUT && browser == BLOCKED )
				s_nPlayed += BLOCK;
			continue;
		}
		int16_t *pBlock = &s_Ring[s_nWritten % RING * CHANNELS];
		if ( s_bPaused )
			std::fill_n( pBlock, BLOCK * CHANNELS, 0 );
		else
			s_Spec.callback( s_Spec.userdata, (Uint8 *)pBlock, BLOCK * CHANNELS * sizeof( int16_t ) );
		SmoothGap( pBlock );
		AddMovies( pBlock );
		s_nWritten += BLOCK;
	}
}

extern "C" SDL_AudioDeviceID __wrap_SDL_OpenAudioDevice( const char *, int bCapture, const SDL_AudioSpec *pDesired, SDL_AudioSpec *pObtained, int )
{
	if ( !bCapture && !pDesired->callback && s_Thread.joinable() )
	{
		SDL_AudioStream *pStream = SDL_NewAudioStream( pDesired->format, pDesired->channels, pDesired->freq, s_Spec.format, CHANNELS, s_Spec.freq );
		if ( !pStream )
			return 0;
		static SDL_AudioDeviceID s_nLast = ENGINE;
		std::lock_guard< std::mutex > lock( s_MovieLock );
		s_Movies[++s_nLast] = { pStream, true };
		return s_nLast;
	}
	if ( bCapture || !pDesired->callback || s_Thread.joinable() || pDesired->format != AUDIO_S16SYS || pDesired->channels != CHANNELS )
	{
		SDL_SetError( "the browser build plays one 16-bit stereo device" );
		return 0;
	}
	s_Spec = *pDesired;
	s_Spec.silence = 0;
	s_Spec.samples = BLOCK;
	s_Spec.size = BLOCK * CHANNELS * sizeof( int16_t );
	*pObtained = s_Spec;
	s_nWritten = s_nPlayed = 0;
	s_bPaused = true;
	s_bClosed = false;
	Speaker_Open( s_Ring, RING, &s_nWritten, &s_nPlayed, &s_nBrowser, &s_nPrefill, s_Spec.freq );
	s_Thread = std::thread( Feed );
	return ENGINE;
}

extern "C" void __wrap_SDL_PauseAudioDevice( SDL_AudioDeviceID id, int bPause )
{
	if ( id == ENGINE )
	{
		s_bPaused = bPause;
		return;
	}
	std::lock_guard< std::mutex > lock( s_MovieLock );
	s_Movies.at( id ).bPaused = bPause;
}

extern "C" int __wrap_SDL_QueueAudio( SDL_AudioDeviceID id, const void *pData, Uint32 bytes )
{
	std::lock_guard< std::mutex > lock( s_MovieLock );
	return SDL_AudioStreamPut( s_Movies.at( id ).pStream, pData, bytes );
}

extern "C" void __wrap_SDL_ClearQueuedAudio( SDL_AudioDeviceID id )
{
	std::lock_guard< std::mutex > lock( s_MovieLock );
	SDL_AudioStreamClear( s_Movies.at( id ).pStream );
}

extern "C" void __wrap_SDL_CloseAudioDevice( SDL_AudioDeviceID id )
{
	if ( id != ENGINE )
	{
		std::lock_guard< std::mutex > lock( s_MovieLock );
		SDL_FreeAudioStream( s_Movies.at( id ).pStream );
		s_Movies.erase( id );
		return;
	}
	if ( !s_Thread.joinable() )
		return;
	s_bClosed = true;
	s_Thread.join();
	Speaker_Close();
}
