// Native ARM64 macOS IBik ("VBik001") implementation backed by FFmpeg (libavformat/libavcodec).
// Decodes Portal 2 Bink (.bik) videos (main menu backgrounds, elevator screens, monitors, cutscenes)
// into the procedural Y, Cr and Cb textures of valve's Bik shader.

#include "avi/ibik.h"
#include "tier0/platform.h"
#include "tier0/dbg.h"
#include "tier1/tier1.h"
#include "tier1/strtools.h"
#include "tier1/keyvalues.h"
#include "tier1/interface.h"
#include "tier1/convar.h"
#include "tier2/tier2.h"
#include "filesystem.h"
#include "materialsystem/imaterialsystem.h"
#include "materialsystem/imaterial.h"
#include "materialsystem/itexture.h"
#include "vtf/vtf.h"
#include "pixelwriter.h"

#include <string>
#include <vector>
#include <unordered_map>
#include <cstring>
#include <cmath>

extern "C" {
#include <libavformat/avformat.h>
#include <libavcodec/avcodec.h>
#include <libavutil/imgutils.h>
#include <libavutil/channel_layout.h>
#include <libswresample/swresample.h>
}
#include <SDL.h>

//-----------------------------------------------------------------------------
// Single playing Bink video instance
//-----------------------------------------------------------------------------
class CFFmpegBikMaterial;

// valve's linux build plays track 0 (front left and right) and track 1 (center), with these gains
static const float s_flTrackGain[] = { 1.0f, 16535.0f / 32768.0f };

// how many seconds ahead of its picture a Bink file stores its sound
static const double s_flSoundLead = 0.75;

class CFFmpegBikRegenerator : public ITextureRegenerator
{
public:
	CFFmpegBikMaterial *m_pOwner;
	int m_nPlane;
	void RegenerateTextureBits( ITexture *pTexture, IVTFTexture *pVTFTexture, Rect_t *pRect ) override;
	void Release() override {}
};

class CFFmpegBikMaterial
{
public:
	AVFormatContext *m_pFmtCtx;
	AVCodecContext *m_pCodecCtx;
	AVFrame *m_pFrame;
	AVFrame *m_pPicture;
	AVPacket *m_pPacket;
	int m_nVideoStream;

	struct AudioTrack_t
	{
		AudioTrack_t() : nStream( -1 ), pCodecCtx( nullptr ), pSwrCtx( nullptr ), pFrame( nullptr ), nMixPos( 0 ) {}
		int nStream;
		AVCodecContext *pCodecCtx;
		SwrContext *pSwrCtx;
		AVFrame *pFrame;
		size_t nMixPos;
	};
	AudioTrack_t m_AudioTracks[ARRAYSIZE( s_flTrackGain )];
	SDL_AudioDeviceID m_AudioDev;
	std::vector<float> m_AudioSamples;
	std::vector<float> m_AudioMix;
	std::vector<int16_t> m_AudioOut;
	float m_flVolume;

	int m_nWidth;
	int m_nHeight;
	double m_flFps;
	int m_nFrameCount;
	int m_nCurFrame;
	int m_nFlags;
	bool m_bPaused;
	bool m_bEOF;
	double m_flLastFrameTime;

	ITexture *m_pTextures[3];
	IMaterial *m_pMaterial;
	CFFmpegBikRegenerator m_Regens[3];

	CFFmpegBikMaterial()
		: m_pFmtCtx( nullptr ), m_pCodecCtx( nullptr ), m_pFrame( nullptr ), m_pPicture( nullptr ), m_pPacket( nullptr )
		, m_nVideoStream( -1 ), m_AudioDev( 0 ), m_flVolume( 1.0f ), m_nWidth( 0 ), m_nHeight( 0 ), m_flFps( 30.0 )
		, m_nFrameCount( 0 ), m_nCurFrame( 0 ), m_nFlags( 0 ), m_bPaused( false ), m_bEOF( false )
		, m_flLastFrameTime( 0.0 ), m_pTextures(), m_pMaterial( nullptr )
	{
	}

	~CFFmpegBikMaterial()
	{
		Shutdown();
	}

	void Shutdown()
	{
		if ( m_pMaterial )
		{
			m_pMaterial->DecrementReferenceCount();
			m_pMaterial->DeleteIfUnreferenced();
			m_pMaterial = nullptr;
		}
		for ( int i = 0; i < ARRAYSIZE( m_pTextures ); ++i )
		{
			ITexture *&pTexture = m_pTextures[i];
			if ( !pTexture )
				continue;
			pTexture->SetTextureRegenerator( nullptr );
			pTexture->DecrementReferenceCount();
			pTexture->DeleteIfUnreferenced();
			pTexture = nullptr;
		}
		if ( m_AudioDev ) { SDL_CloseAudioDevice( m_AudioDev ); m_AudioDev = 0; }
		CloseAudioTracks();
		if ( m_pPacket ) { av_packet_free( &m_pPacket ); }
		if ( m_pFrame ) { av_frame_free( &m_pFrame ); }
		if ( m_pPicture ) { av_frame_free( &m_pPicture ); }
		if ( m_pCodecCtx ) { avcodec_free_context( &m_pCodecCtx ); }
		if ( m_pFmtCtx ) { avformat_close_input( &m_pFmtCtx ); }
	}

	void DownloadTextures()
	{
		for ( int i = 0; i < ARRAYSIZE( m_pTextures ); ++i )
			m_pTextures[i]->Download();
	}

	void RefreshVolume()
	{
		if ( g_pCVar )
		{
			if ( ConVar *pVol = g_pCVar->FindVar( "volume" ) )
			{
				float v = pVol->GetFloat();
				m_flVolume = ( v < 0.0f ) ? 0.0f : ( ( v > 1.0f ) ? 1.0f : v );
			}
		}
	}

	void CloseAudioTracks()
	{
		for ( int i = 0; i < ARRAYSIZE( m_AudioTracks ); ++i )
		{
			AudioTrack_t &track = m_AudioTracks[i];
			swr_free( &track.pSwrCtx );
			av_frame_free( &track.pFrame );
			avcodec_free_context( &track.pCodecCtx );
			track.nStream = -1;
		}
	}

	void DecodeAudioPacket( int nTrack )
	{
		AudioTrack_t &track = m_AudioTracks[nTrack];
		if ( avcodec_send_packet( track.pCodecCtx, m_pPacket ) < 0 )
			return;
		const int nChannels = track.pCodecCtx->ch_layout.nb_channels;
		size_t &nMixPos = track.nMixPos;
		while ( avcodec_receive_frame( track.pCodecCtx, track.pFrame ) == 0 )
		{
			const int nSamples = track.pFrame->nb_samples;
			m_AudioSamples.resize( (size_t)nSamples * nChannels );
			uint8_t *pOut = reinterpret_cast<uint8_t *>( m_AudioSamples.data() );
			swr_convert( track.pSwrCtx, &pOut, nSamples,
				const_cast<const uint8_t **>( track.pFrame->extended_data ), nSamples );
			if ( m_AudioMix.size() < nMixPos + (size_t)nSamples * 2 )
				m_AudioMix.resize( nMixPos + (size_t)nSamples * 2 );
			for ( int i = 0; i < nSamples; ++i )
			{
				const float *pSample = &m_AudioSamples[(size_t)i * nChannels];
				m_AudioMix[nMixPos++] += pSample[0] * s_flTrackGain[nTrack];
				m_AudioMix[nMixPos++] += pSample[nChannels - 1] * s_flTrackGain[nTrack];
			}
			av_frame_unref( track.pFrame );
		}
	}

	void QueueAudioMix()
	{
		// some files store a few tracks of one packet a frame later than the others
		size_t nReady = m_AudioMix.size();
		for ( int i = 0; i < ARRAYSIZE( m_AudioTracks ); ++i )
		{
			const AudioTrack_t &track = m_AudioTracks[i];
			if ( track.nStream >= 0 ) nReady = MIN( nReady, track.nMixPos );
		}
		m_AudioOut.resize( nReady );
		for ( size_t i = 0; i < nReady; ++i )
			m_AudioOut[i] = (int16_t)clamp( m_AudioMix[i] * 32767.0f * m_flVolume, -32768.0f, 32767.0f );
		SDL_QueueAudio( m_AudioDev, m_AudioOut.data(), (Uint32)( m_AudioOut.size() * sizeof( int16_t ) ) );
		m_AudioMix.erase( m_AudioMix.begin(), m_AudioMix.begin() + nReady );
		for ( int i = 0; i < ARRAYSIZE( m_AudioTracks ); ++i )
		{
			AudioTrack_t &track = m_AudioTracks[i];
			if ( track.nStream >= 0 ) track.nMixPos -= nReady;
		}
	}

	void ClearAudio()
	{
		if ( m_AudioDev ) SDL_ClearQueuedAudio( m_AudioDev );
		m_AudioMix.clear();
		for ( int i = 0; i < ARRAYSIZE( m_AudioTracks ); ++i )
		{
			AudioTrack_t &track = m_AudioTracks[i];
			if ( track.nStream >= 0 ) avcodec_flush_buffers( track.pCodecCtx );
			track.nMixPos = 0;
		}
	}

	bool DecodeNextFrame()
	{
		if ( !m_pFmtCtx || !m_pCodecCtx )
			return false;

		while ( true )
		{
			int ret = avcodec_receive_frame( m_pCodecCtx, m_pFrame );
			if ( ret == 0 )
			{
				av_frame_unref( m_pPicture );
				av_frame_move_ref( m_pPicture, m_pFrame );
				m_nCurFrame++;
				return true;
			}
			if ( ret != AVERROR( EAGAIN ) && ret != AVERROR_EOF )
				return false;

			int readRet = av_read_frame( m_pFmtCtx, m_pPacket );
			if ( readRet < 0 )
			{
				if ( m_nFlags & BIK_LOOP )
				{
					av_seek_frame( m_pFmtCtx, -1, 0, AVSEEK_FLAG_BACKWARD );
					avcodec_flush_buffers( m_pCodecCtx );
					ClearAudio();
					m_nCurFrame = 0;
					if ( av_read_frame( m_pFmtCtx, m_pPacket ) < 0 )
					{
						m_bEOF = true;
						return false;
					}
				}
				else
				{
					m_bEOF = true;
					return false;
				}
			}

			if ( m_pPacket->stream_index == m_nVideoStream )
			{
				avcodec_send_packet( m_pCodecCtx, m_pPacket );
				// a Bink frame stores the audio of every track before its video
				if ( m_AudioDev ) QueueAudioMix();
			}
			else
			{
				for ( int nTrack = 0; nTrack < ARRAYSIZE( m_AudioTracks ); ++nTrack )
				{
					if ( m_pPacket->stream_index == m_AudioTracks[nTrack].nStream )
						DecodeAudioPacket( nTrack );
				}
			}
			av_packet_unref( m_pPacket );
		}
	}

	bool Init( const char *pMaterialName, const char *pFullPath, int flags )
	{
		m_nFlags = flags;
		if ( avformat_open_input( &m_pFmtCtx, pFullPath, nullptr, nullptr ) < 0 )
		{
			Warning( "[bik_ffmpeg] Failed to open: %s\n", pFullPath );
			return false;
		}
		if ( avformat_find_stream_info( m_pFmtCtx, nullptr ) < 0 )
			return false;

		const AVCodec *pCodec = nullptr;
		m_nVideoStream = av_find_best_stream( m_pFmtCtx, AVMEDIA_TYPE_VIDEO, -1, -1, &pCodec, 0 );
		if ( m_nVideoStream < 0 || !pCodec )
			return false;

		AVStream *pStream = m_pFmtCtx->streams[m_nVideoStream];
		m_pCodecCtx = avcodec_alloc_context3( pCodec );
		if ( !m_pCodecCtx )
			return false;
		if ( avcodec_parameters_to_context( m_pCodecCtx, pStream->codecpar ) < 0 )
			return false;
		m_pCodecCtx->thread_count = 2;
		if ( avcodec_open2( m_pCodecCtx, pCodec, nullptr ) < 0 )
			return false;

		m_nWidth = m_pCodecCtx->width;
		m_nHeight = m_pCodecCtx->height;
		if ( m_nWidth <= 0 || m_nHeight <= 0 )
			return false;
		if ( m_pCodecCtx->pix_fmt != AV_PIX_FMT_YUV420P && m_pCodecCtx->pix_fmt != AV_PIX_FMT_YUVA420P )
			return false;

		AVRational fr = pStream->avg_frame_rate.num > 0 ? pStream->avg_frame_rate : pStream->r_frame_rate;
		m_flFps = ( fr.num > 0 && fr.den > 0 ) ? av_q2d( fr ) : 30.0;
		if ( m_flFps < 1.0 || m_flFps > 240.0 )
			m_flFps = 30.0;

		if ( pStream->nb_frames > 0 )
			m_nFrameCount = (int)pStream->nb_frames;
		else if ( m_pFmtCtx->duration > 0 )
			m_nFrameCount = (int)( (double)m_pFmtCtx->duration / (double)AV_TIME_BASE * m_flFps + 0.5 );
		else
			m_nFrameCount = 1;

		m_pFrame = av_frame_alloc();
		m_pPicture = av_frame_alloc();
		m_pPacket = av_packet_alloc();

		// Optional audio (skipped when BIK_NO_AUDIO is set or file has no audio)
		if ( !( flags & BIK_NO_AUDIO ) )
		{
			int nRate = 0;
			for ( unsigned int i = 0; i < m_pFmtCtx->nb_streams; ++i )
			{
				AVStream *pAStream = m_pFmtCtx->streams[i];
				if ( pAStream->codecpar->codec_type != AVMEDIA_TYPE_AUDIO || (unsigned int)pAStream->id >= ARRAYSIZE( m_AudioTracks ) )
					continue;
				AudioTrack_t &track = m_AudioTracks[pAStream->id];
				const AVCodec *pAudioCodec = avcodec_find_decoder( pAStream->codecpar->codec_id );
				if ( !pAudioCodec || track.pCodecCtx )
					continue;
				track.pCodecCtx = avcodec_alloc_context3( pAudioCodec );
				track.pFrame = av_frame_alloc();
				if ( avcodec_parameters_to_context( track.pCodecCtx, pAStream->codecpar ) >= 0 &&
					avcodec_open2( track.pCodecCtx, pAudioCodec, nullptr ) >= 0 &&
					swr_alloc_set_opts2( &track.pSwrCtx,
						&track.pCodecCtx->ch_layout, AV_SAMPLE_FMT_FLT, track.pCodecCtx->sample_rate,
						&track.pCodecCtx->ch_layout, track.pCodecCtx->sample_fmt, track.pCodecCtx->sample_rate,
						0, nullptr ) == 0 && swr_init( track.pSwrCtx ) == 0 )
				{
					track.nStream = i;
					nRate = track.pCodecCtx->sample_rate;
				}
			}

			if ( nRate )
			{
				if ( !( SDL_WasInit( SDL_INIT_AUDIO ) & SDL_INIT_AUDIO ) )
					SDL_InitSubSystem( SDL_INIT_AUDIO );
				SDL_AudioSpec want = {};
				want.freq = nRate;
				want.format = AUDIO_S16SYS;
				want.channels = 2;
				want.samples = 1024;
				m_AudioDev = SDL_OpenAudioDevice( nullptr, 0, &want, nullptr, 0 );
				if ( m_AudioDev )
				{
					RefreshVolume();
					SDL_PauseAudioDevice( m_AudioDev, 0 );
				}
				else
				{
					CloseAudioTracks();
				}
			}
		}

		if ( !DecodeNextFrame() )
			return false;
		m_flLastFrameTime = Plat_FloatTime();

		if ( !materials )
			return false;

		static uint64_t s_nUniqueId = 0;
		uint64_t uid = ++s_nUniqueId;
		// the texture manager drops extensions, and an elevator's material is named after its .bik file
		char szBaseName[MAX_PATH];
		Q_StripExtension( pMaterialName, szBaseName, sizeof( szBaseName ) );
		std::string uniqueMatName = std::string( szBaseName ) + "_" + std::to_string( uid );
		KeyValues *pVMT = new KeyValues( "Bik" );
		static const char *const s_pPlaneVars[] = { "$ytexture", "$cbtexture", "$crtexture" };
		for ( int i = 0; i < ARRAYSIZE( m_pTextures ); ++i )
		{
			std::string texName = uniqueMatName + &s_pPlaneVars[i][1];
			m_Regens[i].m_pOwner = this;
			m_Regens[i].m_nPlane = i;
			m_pTextures[i] = materials->CreateProceduralTexture(
				texName.c_str(),
				TEXTURE_GROUP_VGUI,
				i ? m_nWidth >> 1 : m_nWidth,
				i ? m_nHeight >> 1 : m_nHeight,
				IMAGE_FORMAT_I8,
				TEXTUREFLAGS_CLAMPS | TEXTUREFLAGS_CLAMPT | TEXTUREFLAGS_NOMIP |
				TEXTUREFLAGS_PROCEDURAL | TEXTUREFLAGS_SINGLECOPY | TEXTUREFLAGS_NOLOD );
			m_pTextures[i]->SetTextureRegenerator( &m_Regens[i] );
			pVMT->SetString( s_pPlaneVars[i], texName.c_str() );
		}
		DownloadTextures();

		pVMT->SetInt( "$nofog", 1 );
		pVMT->SetInt( "$spriteorientation", 3 );
		pVMT->SetInt( "$translucent", 1 );
		pVMT->SetInt( "$vertexcolor", 1 );
		pVMT->SetInt( "$vertexalpha", 1 );
		pVMT->SetInt( "$nolod", 1 );
		pVMT->SetInt( "$nomip", 1 );
		pVMT->SetInt( "$nobasetexture", 1 );
		m_pMaterial = materials->CreateMaterial( uniqueMatName.c_str(), pVMT );
		if ( !m_pMaterial )
			return false;
		m_pMaterial->Refresh();
		return true;
	}
};

void CFFmpegBikRegenerator::RegenerateTextureBits( ITexture *pTexture, IVTFTexture *pVTFTexture, Rect_t *pRect )
{
	const AVFrame *pPicture = m_pOwner->m_pPicture;
	const int nWidth = MIN( pVTFTexture->Width(), pPicture->linesize[m_nPlane] );
	for ( int y = 0; y < pVTFTexture->Height(); ++y )
	{
		memcpy( pVTFTexture->ImageData() + y * pVTFTexture->RowSizeInBytes( 0 ),
			pPicture->data[m_nPlane] + y * pPicture->linesize[m_nPlane], nWidth );
	}
}

//-----------------------------------------------------------------------------
// IBik AppSystem implementation
//-----------------------------------------------------------------------------
class CFFmpegBik : public CTier2AppSystem<IBik>
{
	typedef CTier2AppSystem<IBik> BaseClass;

	std::unordered_map<BIKMaterial_t, CFFmpegBikMaterial *> m_Materials;
	BIKMaterial_t m_NextHandle;
	int m_nGlobalAlloc;

	static bool ResolveBikPath( const char *pFileName, const char *pPathID, char *pOut, int nOutSize )
	{
		if ( !pFileName || !pFileName[0] || !g_pFullFileSystem )
			return false;

		std::vector<std::string> baseCandidates;
		baseCandidates.push_back( pFileName );
		if ( Q_strnicmp( pFileName, "media/", 6 ) != 0 && Q_strnicmp( pFileName, "media\\", 6 ) != 0 )
			baseCandidates.push_back( std::string( "media/" ) + pFileName );

		std::vector<std::string> candidates;
		for ( size_t i = 0; i < baseCandidates.size(); ++i )
		{
			const std::string &b = baseCandidates[i];
			candidates.push_back( b );
			if ( b.size() < 4 || Q_stricmp( b.c_str() + b.size() - 4, ".bik" ) != 0 )
				candidates.push_back( b + ".bik" );
		}

		for ( size_t i = 0; i < candidates.size(); ++i )
		{
			std::string norm = candidates[i];
			for ( size_t j = 0; j < norm.size(); ++j ) if ( norm[j] == '\\' ) norm[j] = '/';
			if ( g_pFullFileSystem->RelativePathToFullPath( norm.c_str(), pPathID, pOut, nOutSize ) )
				return true;
			// Lowercase fallback for case-sensitive volumes
			for ( size_t j = 0; j < norm.size(); ++j ) if ( norm[j] >= 'A' && norm[j] <= 'Z' ) norm[j] = norm[j] - 'A' + 'a';
			if ( g_pFullFileSystem->RelativePathToFullPath( norm.c_str(), pPathID, pOut, nOutSize ) )
				return true;
		}
		return false;
	}

	CFFmpegBikMaterial *FindMat( BIKMaterial_t h )
	{
		auto it = m_Materials.find( h );
		return ( it != m_Materials.end() ) ? it->second : nullptr;
	}

public:
	CFFmpegBik() : m_NextHandle( 1 ), m_nGlobalAlloc( 0 ) {}

	void *QueryInterface( const char *pInterfaceName ) override
	{
		if ( !Q_strncmp( pInterfaceName, BIK_INTERFACE_VERSION, Q_strlen( BIK_INTERFACE_VERSION ) + 1 ) )
			return static_cast<IBik *>( this );
		return nullptr;
	}

	void Shutdown() override
	{
		for ( auto it = m_Materials.begin(); it != m_Materials.end(); ++it )
			delete it->second;
		m_Materials.clear();
		BaseClass::Shutdown();
	}

	BIKMaterial_t CreateMaterial( const char *pMaterialName, const char *pFileName, const char *pPathID, int flags = 0 ) override
	{
		char fullPath[MAX_PATH] = {};
		if ( !ResolveBikPath( pFileName, pPathID, fullPath, sizeof( fullPath ) ) )
		{
			Warning( "[bik_ffmpeg] Could not resolve movie path: %s\n", pFileName ? pFileName : "(null)" );
			return BIKMATERIAL_INVALID;
		}

		CFFmpegBikMaterial *pMat = new CFFmpegBikMaterial();
		if ( !pMat->Init( pMaterialName, fullPath, flags ) )
		{
			delete pMat;
			return BIKMATERIAL_INVALID;
		}

		BIKMaterial_t h = m_NextHandle++;
		if ( h == BIKMATERIAL_INVALID )
			h = m_NextHandle++;
		m_Materials[h] = pMat;
		return h;
	}

	void DestroyMaterial( BIKMaterial_t hMaterial ) override
	{
		auto it = m_Materials.find( hMaterial );
		if ( it != m_Materials.end() )
		{
			delete it->second;
			m_Materials.erase( it );
		}
	}

	bool Update( BIKMaterial_t hMaterial ) override
	{
		CFFmpegBikMaterial *pMat = FindMat( hMaterial );
		if ( !pMat )
			return false;
		if ( pMat->m_bPaused )
			return true;
		double now = Plat_FloatTime();
		const double flFrameTime = 1.0 / pMat->m_flFps;
		if ( ( now - pMat->m_flLastFrameTime ) < flFrameTime )
			return !pMat->m_bEOF;
		// skip pictures to stay with the sound, which only stops when a stall outlasts its lead
		pMat->m_flLastFrameTime = MAX( pMat->m_flLastFrameTime, now - s_flSoundLead );
		do
		{
			if ( !pMat->DecodeNextFrame() )
				return false;
			pMat->m_flLastFrameTime += flFrameTime;
		} while ( ( now - pMat->m_flLastFrameTime ) >= flFrameTime );
		pMat->DownloadTextures();
		return true;
	}

	bool ReadyForSwap( BIKMaterial_t hMaterial ) override
	{
		CFFmpegBikMaterial *pMat = FindMat( hMaterial );
		if ( !pMat || pMat->m_bPaused || pMat->m_bEOF )
			return false;
		double now = Plat_FloatTime();
		return ( now - pMat->m_flLastFrameTime ) >= ( 1.0 / pMat->m_flFps );
	}

	IMaterial *GetMaterial( BIKMaterial_t hMaterial ) override
	{
		CFFmpegBikMaterial *pMat = FindMat( hMaterial );
		return pMat ? pMat->m_pMaterial : nullptr;
	}

	void GetTexCoordRange( BIKMaterial_t hMaterial, float *pMaxU, float *pMaxV ) override
	{
		if ( pMaxU ) *pMaxU = 1.0f;
		if ( pMaxV ) *pMaxV = 1.0f;
	}

	void GetFrameSize( BIKMaterial_t hMaterial, int *pWidth, int *pHeight ) override
	{
		CFFmpegBikMaterial *pMat = FindMat( hMaterial );
		if ( pWidth ) *pWidth = pMat ? pMat->m_nWidth : 0;
		if ( pHeight ) *pHeight = pMat ? pMat->m_nHeight : 0;
	}

	int GetFrameRate( BIKMaterial_t hMaterial ) override
	{
		CFFmpegBikMaterial *pMat = FindMat( hMaterial );
		return pMat ? (int)( pMat->m_flFps + 0.5 ) : 30;
	}

	int GetFrameCount( BIKMaterial_t hMaterial ) override
	{
		CFFmpegBikMaterial *pMat = FindMat( hMaterial );
		return pMat ? pMat->m_nFrameCount : 0;
	}

	int GetFrame( BIKMaterial_t hMaterial ) override
	{
		CFFmpegBikMaterial *pMat = FindMat( hMaterial );
		return pMat ? pMat->m_nCurFrame : 0;
	}

	void SetFrame( BIKMaterial_t hMaterial, float flFrame ) override
	{
		CFFmpegBikMaterial *pMat = FindMat( hMaterial );
		if ( !pMat || !pMat->m_pFmtCtx || pMat->m_nVideoStream < 0 )
			return;
		AVStream *pStream = pMat->m_pFmtCtx->streams[pMat->m_nVideoStream];
		double secs = ( flFrame > 0.0f ) ? ( flFrame / pMat->m_flFps ) : 0.0;
		int64_t ts = (int64_t)( secs / av_q2d( pStream->time_base ) );
		av_seek_frame( pMat->m_pFmtCtx, pMat->m_nVideoStream, ts, AVSEEK_FLAG_BACKWARD );
		avcodec_flush_buffers( pMat->m_pCodecCtx );
		pMat->ClearAudio();
		pMat->m_nCurFrame = (int)flFrame;
		pMat->m_bEOF = false;
		if ( pMat->DecodeNextFrame() )
			pMat->DownloadTextures();
		pMat->m_flLastFrameTime = Plat_FloatTime();
	}

	void Pause( BIKMaterial_t hMaterial ) override
	{
		if ( CFFmpegBikMaterial *pMat = FindMat( hMaterial ) )
		{
			pMat->m_bPaused = true;
			if ( pMat->m_AudioDev ) SDL_PauseAudioDevice( pMat->m_AudioDev, 1 );
		}
	}

	void Unpause( BIKMaterial_t hMaterial ) override
	{
		if ( CFFmpegBikMaterial *pMat = FindMat( hMaterial ) )
		{
			pMat->m_bPaused = false;
			pMat->m_flLastFrameTime = Plat_FloatTime();
			if ( pMat->m_AudioDev ) SDL_PauseAudioDevice( pMat->m_AudioDev, 0 );
		}
	}

	int GetGlobalMaterialAllocationNumber( void ) override { return m_nGlobalAlloc++; }
	bool PrecacheMovie( const char *pFileName, const char *pPathID = NULL ) override { return true; }
	void *GetPrecachedMovie( const char *pFileName ) override { return nullptr; }
	void EvictPrecachedMovie( const char *pFileName ) override {}
	void EvictAllPrecachedMovies() override {}
	void UpdateVolume( BIKMaterial_t hMaterial ) override
	{
		if ( CFFmpegBikMaterial *pMat = FindMat( hMaterial ) )
			pMat->RefreshVolume();
	}
	bool IsMovieResidentInMemory( BIKMaterial_t hMaterial ) override { return FindMat( hMaterial ) != nullptr; }

#ifdef LINUX
	// IBik's Linux SDL-audio hooks (public/avi/ibik.h). This implementation
	// already opens its own per-material SDL audio device, so the engine's
	// device is not needed; return false so snd_dev_sdl does not double-drive it.
	bool SetSDLDevice( int frequency, uint16 format, int nchannels ) override { (void)frequency; (void)format; (void)nchannels; return false; }
	bool SDLMixerAudioCallback( void *stream, int len ) override { (void)stream; (void)len; return false; }
#elif defined( _WIN32 )
	// the engine turns its sound off when these fail
	bool SetDirectSoundDevice( void *pDevice ) override { return true; }
	bool SetMilesSoundDevice( void *pDevice ) override { return true; }
#endif
};

static CFFmpegBik g_FFmpegBik;
EXPOSE_SINGLE_INTERFACE_GLOBALVAR( CFFmpegBik, IBik, BIK_INTERFACE_VERSION, g_FFmpegBik );
