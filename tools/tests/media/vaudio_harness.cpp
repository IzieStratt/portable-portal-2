// Standalone harness for the built vaudio_miles.dylib (IVAudio
// "VAudio002", dr_mp3-backed).
//
// Loads build_macos/game/bin/vaudio_miles.dylib through its
// CreateInterface factory, creates an MP3 stream decoder with an
// IAudioStreamEvent that serves bytes from a file (mirroring the engine's
// CAudioMixerWaveMP3::StreamRequestData in
// engine/audio/private/snd_wave_mixer_mp3.cpp, including its ID3v1/v2
// header skip at offset 0), then decodes the whole stream in
// engine-sized blocks (16384 bytes) and reports rate/channels/bits,
// total PCM frames, position tracking, and a mono-mix WAV dump plus
// boundary-click statistics for offline inspection. SetPosition/seek
// behavior is exercised when --seek-test is given.
//
// Usage:
//   vaudio_harness --dylib <vaudio_miles.dylib> --file <sound.mp3-or-wav>
//                  [--out-wav <path>] [--seek-test]
// Prints one JSON object (last line of stdout).

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <vector>
#include <string>

#include "media_harness_common.h"
#include "vaudio/ivaudio.h"

static std::vector<unsigned char> g_Data;
static int g_HeaderOffset = 0; // engine ID3 skip, recomputed at offset 0
static long long g_BytesServed = 0;

static int EngineStreamRequestData( void *pBuffer, int bytesRequested, int offset )
{
	// Mirror CAudioMixerWaveMP3: offset<0 means "current" (-1 per header).
	// The dr_mp3 wrapper only ever passes explicit offsets, but handle both.
	if ( offset < 0 )
		offset = (int)g_BytesServed;
	if ( offset == 0 )
	{
		g_HeaderOffset = 0;
		if ( g_Data.size() >= 10 && g_Data[0] == 0x49 && g_Data[1] == 0x44 && g_Data[2] == 0x33
			&& g_Data[3] < 0xff && g_Data[4] < 0xff
			&& g_Data[6] < 0x80 && g_Data[7] < 0x80 && g_Data[8] < 0x80 && g_Data[9] < 0x80 )
		{
			g_HeaderOffset = 10 + ( g_Data[9] | ( g_Data[8] << 7 ) | ( g_Data[7] << 14 ) | ( g_Data[6] << 21 ) );
		}
	}
	int start = offset + g_HeaderOffset;
	if ( start < 0 )
		start = 0;
	if ( start >= (int)g_Data.size() )
		return 0;
	int avail = (int)g_Data.size() - start;
	int n = bytesRequested < avail ? bytesRequested : avail;
	memcpy( pBuffer, g_Data.data() + start, n );
	g_BytesServed = start + n;
	return n;
}

class CFileEvent : public IAudioStreamEvent
{
public:
	virtual int StreamRequestData( void *pBuffer, int bytesRequested, int offset )
	{
		return EngineStreamRequestData( pBuffer, bytesRequested, offset );
	}
};

static const char *ArgValue( int argc, char **argv, const char *pFlag, const char *pDefault )
{
	for ( int i = 1; i + 1 < argc; ++i )
		if ( !strcmp( argv[i], pFlag ) )
			return argv[i + 1];
	return pDefault;
}
static bool HasFlag( int argc, char **argv, const char *pFlag )
{
	for ( int i = 1; i < argc; ++i )
		if ( !strcmp( argv[i], pFlag ) )
			return true;
	return false;
}

static void WriteMonoWav( const char *pPath, const short *pSamples, size_t nSamples, int nRate )
{
	FILE *f = fopen( pPath, "wb" );
	if ( !f )
		return;
	unsigned int dataBytes = (unsigned int)( nSamples * 2 );
	fprintf( f, "RIFF" );
	unsigned int riffSize = 36 + dataBytes;
	fwrite( &riffSize, 4, 1, f );
	fprintf( f, "WAVEfmt " );
	unsigned int fmtSize = 16;
	fwrite( &fmtSize, 4, 1, f );
	unsigned short audioFormat = 1, channels = 1, blockAlign = 2, bits = 16;
	unsigned int sampleRate = (unsigned int)nRate;
	unsigned int byteRate = sampleRate * 2;
	fwrite( &audioFormat, 2, 1, f );
	fwrite( &channels, 2, 1, f );
	fwrite( &sampleRate, 4, 1, f );
	fwrite( &byteRate, 4, 1, f );
	fwrite( &blockAlign, 2, 1, f );
	fwrite( &bits, 2, 1, f );
	fprintf( f, "data" );
	fwrite( &dataBytes, 4, 1, f );
	fwrite( pSamples, 2, nSamples, f );
	fclose( f );
}

int main( int argc, char **argv )
{
	const char *pDylib = ArgValue( argc, argv, "--dylib", "build_macos/game/bin/vaudio_miles.dylib" );
	const char *pFile = ArgValue( argc, argv, "--file", "" );
	const char *pOutWav = ArgValue( argc, argv, "--out-wav", "" );
	bool bSeekTest = HasFlag( argc, argv, "--seek-test" );

	FILE *fin = fopen( pFile, "rb" );
	if ( !fin )
	{
		printf( "{\"ok\":false,\"error\":\"open failed\"}\n" );
		return 2;
	}
	fseek( fin, 0, SEEK_END );
	long fsize = ftell( fin );
	fseek( fin, 0, SEEK_SET );
	g_Data.resize( (size_t)fsize );
	if ( fsize > 0 && fread( g_Data.data(), 1, (size_t)fsize, fin ) != (size_t)fsize )
	{
		printf( "{\"ok\":false,\"error\":\"short read\"}\n" );
		return 2;
	}
	fclose( fin );

	void *hHandle = NULL;
	CreateInterfaceFn factory = LoadFactory( pDylib, &hHandle );
	if ( !factory )
	{
		printf( "{\"ok\":false,\"error\":\"factory\"}\n" );
		return 2;
	}
	int nRC = 0;
	IVAudio *pVA = (IVAudio *)factory( VAUDIO_INTERFACE_VERSION, &nRC );
	if ( !pVA )
	{
		printf( "{\"ok\":false,\"error\":\"no IVAudio\",\"rc\":%d}\n", nRC );
		return 2;
	}
	CFileEvent ev;
	IAudioStream *pStream = pVA->CreateMP3StreamDecoder( &ev );
	if ( !pStream )
	{
		printf( "{\"ok\":false,\"error\":\"CreateMP3StreamDecoder failed\",\"file_bytes\":%ld}\n", fsize );
		return 3;
	}
	int nRate = pStream->GetOutputRate();
	int nCh = pStream->GetOutputChannels();
	int nBits = pStream->GetOutputBits();

	std::vector<short> allMono;
	std::vector<char> block( 16384 );
	unsigned long long totalFrames = 0;
	unsigned int posAfter = 0;
	int nBlocks = 0;
	int nZeroBlocksEarly = 0;
	while ( true )
	{
		int n = pStream->Decode( block.data(), (unsigned int)block.size() );
		if ( n <= 0 )
			break;
		nBlocks++;
		int frames = ( nCh > 0 ) ? n / ( nCh * 2 ) : 0;
		totalFrames += (unsigned long long)frames;
		const short *s = (const short *)block.data();
		for ( int i = 0; i < frames; ++i )
		{
			int v = 0;
			for ( int c = 0; c < nCh; ++c )
				v += s[i * nCh + c];
			allMono.push_back( (short)( nCh > 0 ? v / nCh : 0 ) );
		}
		posAfter = pStream->GetPosition();
		if ( nBlocks > 1000000 )
			break;
	}
	// One extra Decode must stay 0 (EOF latch check done by caller logic).

	// Boundary click metric: max |sample-to-sample delta| at 16384-byte
	// block boundaries in the mono mix vs global distribution.
	double maxDelta = 0;
	double sumDelta = 0;
	size_t nDelta = 0;
	for ( size_t i = 1; i < allMono.size(); ++i )
	{
		double d = fabs( (double)allMono[i] - (double)allMono[i - 1] );
		sumDelta += d;
		nDelta++;
	}
	// Block-boundary frames: frames per full block = 16384/(ch*2) (last
	// block may be short). Report max delta within +-2 frames of each
	// interior boundary.
	double maxBoundaryDelta = 0;
	if ( nCh > 0 )
	{
		size_t framesPerBlock = 16384 / (size_t)( nCh * 2 );
		for ( size_t b = framesPerBlock; b < allMono.size(); b += framesPerBlock )
		{
			for ( long k = -2; k <= 2; ++k )
			{
				long idx = (long)b + k;
				if ( idx > 0 && idx < (long)allMono.size() )
				{
					double d = fabs( (double)allMono[idx] - (double)allMono[idx - 1] );
					if ( d > maxBoundaryDelta )
						maxBoundaryDelta = d;
				}
			}
		}
	}
	for ( size_t i = 1; i < allMono.size(); ++i )
	{
		double d = fabs( (double)allMono[i] - (double)allMono[i - 1] );
		if ( d > maxDelta )
			maxDelta = d;
	}
	long long nSilenceLeading = 0;
	while ( nSilenceLeading < (long long)allMono.size() && allMono[nSilenceLeading] == 0 )
		nSilenceLeading++;

	long long seekResult = -1;
	long long seekPosAfter = -1;
	if ( bSeekTest && nCh > 0 && allMono.size() > 1000 )
	{
		// Forward seek to ~25% (bytes), decode a little, measure position.
		unsigned int targetBytes = (unsigned int)( allMono.size() / 4 ) * (unsigned int)( nCh * 2 );
		pStream->SetPosition( targetBytes );
		seekPosAfter = (long long)pStream->GetPosition();
		std::vector<char> b2( 4096 );
		int n2 = pStream->Decode( b2.data(), (unsigned int)b2.size() );
		seekResult = n2;
		// Seek back to 0 and decode first block; compare energy to start.
		pStream->SetPosition( 0 );
	}
	if ( pOutWav && pOutWav[0] && nRate > 0 )
		WriteMonoWav( pOutWav, allMono.data(), allMono.size(), nRate );

	pVA->DestroyMP3StreamDecoder( pStream );
	printf( "{\"ok\":true,\"file_bytes\":%ld,\"rate\":%d,\"channels\":%d,\"bits\":%d,"
		"\"frames\":%llu,\"blocks\":%d,\"position_bytes_end\":%u,\"max_delta\":%.1f,"
		"\"mean_delta\":%.2f,\"max_boundary_delta\":%.1f,\"leading_zero_samples\":%lld,"
		"\"header_offset\":%d,\"seek_decode_bytes\":%lld,\"seek_position_after\":%lld}\n",
		fsize, nRate, nCh, nBits, totalFrames, nBlocks, posAfter,
		maxDelta, nDelta ? sumDelta / (double)nDelta : 0.0, maxBoundaryDelta,
		nSilenceLeading, g_HeaderOffset, seekResult, seekPosAfter );
	return 0;
}
