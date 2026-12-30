// textures. webgl takes fewer pixel layouts than opengl and has no switch for srgb decoding, so pixels are converted here,
// and a render target keeps a linear and an srgb copy when the game writes it both ways

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <algorithm>
#include "gl.h"
#include "stats.h"

const GLenum g_TextureTargets[TARGET_COUNT] = { GL_TEXTURE_2D, GL_TEXTURE_3D, GL_TEXTURE_CUBE_MAP };

static std::vector< Texture_t * > s_Textures;
static int s_nActiveUnit;
static GLuint s_Bound[16][TARGET_COUNT];		// what togl bound
static GLuint s_RealBound[16][TARGET_COUNT];
static int s_nRealUnit = -1;
static int s_nRowLength, s_nSkipPixels, s_nSkipRows;

static int TargetIndex( GLenum target )
{
	return target == GL_TEXTURE_2D ? TARGET_2D : target == GL_TEXTURE_3D ? TARGET_3D : TARGET_CUBE;
}

Texture_t *FindTexture( GLuint name )
{
	return name < s_Textures.size() ? s_Textures[name] : NULL;
}

Texture_t *BoundTexture( int unit, int target )
{
	return FindTexture( s_Bound[unit][target] );
}

static void Activate( int unit )
{
	if ( s_nRealUnit != unit )
		glActiveTexture( GL_TEXTURE0 + unit );
	s_nRealUnit = unit;
}

void BindReal( int unit, int target, GLuint name )
{
	if ( s_RealBound[unit][target] == name )
		return;
	Activate( unit );
	glBindTexture( g_TextureTargets[target], name );
	s_RealBound[unit][target] = name;
}

void MakeMipmaps( GLuint name )
{
	BindReal( 0, TARGET_2D, name );
	Activate( 0 );
	glGenerateMipmap( GL_TEXTURE_2D );
}

void BindForDraw( int unit, int target )
{
	Texture_t *pTexture = BoundTexture( unit, target );
	BindReal( unit, target, pTexture ? pTexture->Name() : 0 );
}

void Web_glActiveTexture( GLenum unit ) { s_nActiveUnit = unit - GL_TEXTURE0; }

void Web_glBindTexture( GLenum target, GLuint name )
{
	if ( target == GL_TEXTURE_1D )
		return;
	s_Bound[s_nActiveUnit][TargetIndex( target )] = name;
	if ( Texture_t *pTexture = FindTexture( name ) )
		pTexture->m_target = target;
}

void Web_glGenTextures( GLsizei count, GLuint *pNames )
{
	CWait wait( WAIT_TEXTURES );
	glGenTextures( count, pNames );
	for ( int i = 0; i < count; i++ )
	{
		if ( pNames[i] >= s_Textures.size() )
			s_Textures.resize( pNames[i] + 256 );
		Texture_t *pTexture = s_Textures[pNames[i]] = new Texture_t();
		pTexture->m_names[0] = pNames[i];
		pTexture->m_nMinFilter = GL_NEAREST_MIPMAP_LINEAR;
		pTexture->m_nMagFilter = GL_LINEAR;
		pTexture->m_nCompare = GL_NONE;
		pTexture->m_bDecode = true;
	}
}

// a new upload to the same place replaces the old one
static void CountBytes( Texture_t &texture, GLenum target, int level, int64_t bytes )
{
	int64_t &counted = texture.m_bytes[{ target, level }];
	g_GLStats.m_nTextureBytes += bytes - counted;
	counted = bytes;
}

void DeleteReal( GLuint name )
{
	glDeleteTextures( 1, &name );
	for ( auto &unit : s_RealBound )
		std::replace( unit, unit + TARGET_COUNT, name, 0u );
}

void Web_glDeleteTextures( GLsizei count, const GLuint *pNames )
{
	CWait wait( WAIT_TEXTURES );
	for ( int i = 0; i < count; i++ )
	{
		Texture_t *pTexture = FindTexture( pNames[i] );
		if ( !pTexture )
			continue;
		ForgetTexture( pNames[i] );
		for ( auto &part : pTexture->m_bytes )
			g_GLStats.m_nTextureBytes -= part.second;
		for ( auto &unit : s_Bound )
			std::replace( unit, unit + TARGET_COUNT, pNames[i], 0u );
		for ( GLuint name : pTexture->m_names )
		{
			if ( name )
				DeleteReal( name );
		}
		s_Textures[pNames[i]] = NULL;
		delete pTexture;
	}
}

GLboolean Web_glIsTexture( GLuint name ) { return FindTexture( name ) != NULL; }

void Web_glPixelStorei( GLenum name, GLint value )
{
	switch ( name )
	{
	case GL_UNPACK_ROW_LENGTH: s_nRowLength = value; break;
	case GL_UNPACK_SKIP_PIXELS: s_nSkipPixels = value; break;
	case GL_UNPACK_SKIP_ROWS: s_nSkipRows = value; break;
	}
}

static void SetFilters( Texture_t &texture )
{
	// opengl es only filters a depth texture that compares
	bool bNearest = texture.m_bDepth && texture.m_nCompare == GL_NONE;
	glTexParameteri( texture.m_target, GL_TEXTURE_MIN_FILTER, bNearest ? GL_NEAREST : texture.m_nMinFilter );
	glTexParameteri( texture.m_target, GL_TEXTURE_MAG_FILTER, bNearest ? GL_NEAREST : texture.m_nMagFilter );
}

static void BindName( Texture_t &texture, GLuint name )
{
	BindReal( s_nActiveUnit, TargetIndex( texture.m_target ), name );
	// uploads and settings go to the active unit
	Activate( s_nActiveUnit );
}

void Web_glTexParameteri( GLenum target, GLenum name, GLint value )
{
	Texture_t *pTexture = BoundTexture( s_nActiveUnit, TargetIndex( target ) );
	if ( !pTexture )
		return;
	switch ( name )
	{
	case GL_TEXTURE_SRGB_DECODE:
		pTexture->m_bDecode = value == GL_DECODE;
		return;
	case GL_TEXTURE_MIN_FILTER: pTexture->m_nMinFilter = value; break;
	case GL_TEXTURE_MAG_FILTER: pTexture->m_nMagFilter = value; break;
	case GL_TEXTURE_COMPARE_MODE: pTexture->m_nCompare = value; break;
	case GL_TEXTURE_WRAP_S:
	case GL_TEXTURE_WRAP_T:
	case GL_TEXTURE_WRAP_R:
		if ( value == GL_CLAMP_TO_BORDER )
		{
			WARN_ONCE( "a texture border reads as its edge" );
			value = GL_CLAMP_TO_EDGE;
		}
		break;
	case GL_TEXTURE_MAX_ANISOTROPY_EXT:
		value = std::max( value, 1 );
		break;
	}
	auto known = std::find_if( pTexture->m_params.begin(), pTexture->m_params.end(), [=]( auto &param ) { return param.first == name; } );
	if ( known == pTexture->m_params.end() )
		pTexture->m_params.push_back( { name, value } );
	else if ( known->second == value )
		return;
	else
		known->second = value;
	for ( GLuint real : pTexture->m_names )
	{
		if ( !real )
			continue;
		BindName( *pTexture, real );
		if ( name == GL_TEXTURE_MIN_FILTER || name == GL_TEXTURE_MAG_FILTER )
			SetFilters( *pTexture );
		else
			glTexParameteri( target, name, value );
		if ( name == GL_TEXTURE_COMPARE_MODE )
			SetFilters( *pTexture );
	}
}

void Web_glTexParameterfv( GLenum, GLenum name, const GLfloat *pValue )
{
	if ( name == GL_TEXTURE_BORDER_COLOR && ( pValue[0] || pValue[1] || pValue[2] || pValue[3] ) )
		WARN_ONCE( "a texture border has the color %g %g %g %g", pValue[0], pValue[1], pValue[2], pValue[3] );
}

// how to hand webgl one of togl's formats. a format that webgl lacks gets a converter from one tight row to another
typedef void ( *ConvertRow_t )( const uint8_t *pFrom, uint8_t *pTo, int count );
struct Layout_t
{
	GLenum m_internal, m_format, m_type;
	int m_nFromBytes, m_nToBytes;
	ConvertRow_t m_pConvert;
};

template< bool bOpaque >
static void SwapRedBlue( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	const uint32_t *pIn = (const uint32_t *)pFrom;
	uint32_t *pOut = (uint32_t *)pTo;
	for ( int i = 0; i < count; i++ )
	{
		uint32_t c = pIn[i];
		pOut[i] = ( bOpaque ? 0xFF000000 : c & 0xFF000000 ) | ( c & 0xFF ) << 16 | ( c & 0xFF00 ) | ( c >> 16 & 0xFF );
	}
}

static void SwapRedBlue3( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	for ( ; count--; pFrom += 3, pTo += 3 )
		pTo[0] = pFrom[2], pTo[1] = pFrom[1], pTo[2] = pFrom[0];
}

static void Expand4444( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	for ( ; count--; pFrom += 2, pTo += 4 )
	{
		int c = *(const uint16_t *)pFrom;
		pTo[0] = ( c >> 8 & 15 ) * 17, pTo[1] = ( c >> 4 & 15 ) * 17, pTo[2] = ( c & 15 ) * 17, pTo[3] = ( c >> 12 ) * 17;
	}
}

template< bool bOpaque >
static void Expand1555( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	for ( ; count--; pFrom += 2, pTo += 4 )
	{
		int c = *(const uint16_t *)pFrom;
		pTo[0] = ( c >> 10 & 31 ) * 255 / 31, pTo[1] = ( c >> 5 & 31 ) * 255 / 31, pTo[2] = ( c & 31 ) * 255 / 31;
		pTo[3] = bOpaque || c >> 15 ? 255 : 0;
	}
}

static void Expand565( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	for ( ; count--; pFrom += 2, pTo += 4 )
	{
		int c = *(const uint16_t *)pFrom;
		pTo[0] = ( c >> 11 ) * 255 / 31, pTo[1] = ( c >> 5 & 63 ) * 255 / 63, pTo[2] = ( c & 31 ) * 255 / 31, pTo[3] = 255;
	}
}

static void ExpandLuminance( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	for ( ; count--; pFrom++, pTo += 4 )
		pTo[0] = pTo[1] = pTo[2] = *pFrom, pTo[3] = 255;
}

static void ExpandLuminanceAlpha( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	for ( ; count--; pFrom += 2, pTo += 4 )
		pTo[0] = pTo[1] = pTo[2] = pFrom[0], pTo[3] = pFrom[1];
}

static void ClampSigned( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	for ( count *= 3; count--; pFrom++, pTo++ )
		*pTo = std::max( (int)(int8_t)*pFrom, 0 ) * 255 / 127;
}

static void Reverse1010102( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	const uint32_t *pIn = (const uint32_t *)pFrom;
	uint32_t *pOut = (uint32_t *)pTo;
	for ( int i = 0; i < count; i++ )
		pOut[i] = pIn[i] >> 22 | ( pIn[i] >> 12 & 1023 ) << 10 | ( pIn[i] >> 2 & 1023 ) << 20 | pIn[i] << 30;
}

static void ShortToHalf( const uint8_t *pFrom, uint8_t *pTo, int count )
{
	const uint16_t *pIn = (const uint16_t *)pFrom;
	uint16_t *pOut = (uint16_t *)pTo;
	for ( count *= 4; count--; pIn++, pOut++ )
	{
		float value = *pIn / 65535.0f;
		uint32_t bits;
		memcpy( &bits, &value, sizeof( bits ) );
		// below the smallest normal number the bits count steps of 2^-24
		*pOut = value < 0x1p-14f ? lrintf( value * 0x1p24f ) : ( bits - ( 112 << 23 ) + ( 1 << 12 ) ) >> 13;
	}
}

static bool IsSRGB( GLenum internal )
{
	switch ( internal )
	{
	case GL_SRGB8:
	case GL_SRGB8_ALPHA8:
	case GL_SRGB_UNSIZED:
	case GL_SLUMINANCE8:
	case GL_SLUMINANCE8_ALPHA8:
	case GL_COMPRESSED_SRGB_S3TC_DXT1_EXT:
	case GL_COMPRESSED_SRGB_ALPHA_S3TC_DXT1_EXT:
	case GL_COMPRESSED_SRGB_ALPHA_S3TC_DXT3_EXT:
	case GL_COMPRESSED_SRGB_ALPHA_S3TC_DXT5_EXT:
		return true;
	}
	return false;
}

static Layout_t FindLayout( GLenum internal, GLenum type )
{
	GLenum rgba = IsSRGB( internal ) ? GL_SRGB8_ALPHA8 : GL_RGBA8;
	switch ( internal )
	{
	case GL_RGBA8:
	case GL_SRGB8_ALPHA8:
		return { rgba, GL_RGBA, GL_UNSIGNED_BYTE, 4, 4, SwapRedBlue< false > };
	case GL_RGB8:
	case GL_SRGB8:
		if ( type == GL_UNSIGNED_INT_8_8_8_8_REV )
			return { rgba, GL_RGBA, GL_UNSIGNED_BYTE, 4, 4, SwapRedBlue< true > };
		return { internal, GL_RGB, GL_UNSIGNED_BYTE, 3, 3, type == GL_BYTE ? ClampSigned : SwapRedBlue3 };
	case GL_RGBA4: return { rgba, GL_RGBA, GL_UNSIGNED_BYTE, 2, 4, Expand4444 };
	case GL_RGB5: return { rgba, GL_RGBA, GL_UNSIGNED_BYTE, 2, 4, Expand1555< true > };
	case GL_RGB5_A1: return { rgba, GL_RGBA, GL_UNSIGNED_BYTE, 2, 4, Expand1555< false > };
	case GL_RGB:
	case GL_SRGB_UNSIZED: return { rgba, GL_RGBA, GL_UNSIGNED_BYTE, 2, 4, Expand565 };
	case GL_LUMINANCE8: return { GL_LUMINANCE, GL_LUMINANCE, GL_UNSIGNED_BYTE, 1, 1, NULL };
	case GL_SLUMINANCE8: return { rgba, GL_RGBA, GL_UNSIGNED_BYTE, 1, 4, ExpandLuminance };
	case GL_LUMINANCE8_ALPHA8: return { GL_LUMINANCE_ALPHA, GL_LUMINANCE_ALPHA, GL_UNSIGNED_BYTE, 2, 2, NULL };
	case GL_SLUMINANCE8_ALPHA8: return { rgba, GL_RGBA, GL_UNSIGNED_BYTE, 2, 4, ExpandLuminanceAlpha };
	case GL_ALPHA8: return { GL_ALPHA, GL_ALPHA, GL_UNSIGNED_BYTE, 1, 1, NULL };
	case GL_RGBA16F: return { internal, GL_RGBA, GL_HALF_FLOAT, 8, 8, NULL };
	case GL_RGBA16:
		if ( !g_bShortTextures )
			return { GL_RGBA16F, GL_RGBA, GL_HALF_FLOAT, 8, 8, ShortToHalf };
		return { internal, GL_RGBA, GL_UNSIGNED_SHORT, 8, 8, NULL };
	case GL_RGBA32F: return { internal, GL_RGBA, GL_FLOAT, 16, 16, NULL };
	case GL_R32F: return { internal, GL_RED, GL_FLOAT, 4, 4, NULL };
	case GL_RGB10_A2: return { internal, GL_RGBA, GL_UNSIGNED_INT_2_10_10_10_REV, 4, 4, Reverse1010102 };
	case GL_DEPTH_COMPONENT16: return { internal, GL_DEPTH_COMPONENT, GL_UNSIGNED_SHORT, 2, 2, NULL };
	case GL_DEPTH_COMPONENT24: return { internal, GL_DEPTH_COMPONENT, GL_UNSIGNED_INT, 4, 4, NULL };
	case GL_DEPTH24_STENCIL8: return { internal, GL_DEPTH_STENCIL, GL_UNSIGNED_INT_24_8, 4, 4, NULL };
	}
	fprintf( stderr, "webgl: unknown texture format %x, type %x\n", internal, type );
	return { GL_RGBA8, GL_RGBA, GL_UNSIGNED_BYTE, 4, 4, NULL };
}

static Texture_t &TextureAt( GLenum target )
{
	bool bFace = target >= GL_TEXTURE_CUBE_MAP_POSITIVE_X && target <= GL_TEXTURE_CUBE_MAP_NEGATIVE_Z;
	return *BoundTexture( s_nActiveUnit, TargetIndex( bFace ? GL_TEXTURE_CUBE_MAP : target ) );
}

// the first upload picks the encoding that the texture keeps
static void Describe( Texture_t &texture, GLenum internal, int level, int width, int height )
{
	if ( level )
		return;
	bool bSRGB = IsSRGB( internal );
	if ( bSRGB && !texture.m_bHasSRGB )
	{
		texture.m_names[1] = texture.m_names[0];
		texture.m_names[0] = 0;
		texture.m_bHasSRGB = texture.m_bStoredSRGB = true;
	}
	texture.m_nWidth = width;
	texture.m_nHeight = height;
	texture.m_internal = internal;
	texture.m_bOpaque = internal == GL_RGB8 || internal == GL_SRGB8;
	texture.m_bDepth = internal == GL_DEPTH_COMPONENT16 || internal == GL_DEPTH_COMPONENT24 || internal == GL_DEPTH24_STENCIL8;
}

static std::vector< uint8_t > s_Converted;

static const uint8_t *Convert( const Layout_t &layout, const uint8_t *pData, int width, int rows, int stride, int rowBytes )
{
	s_Converted.resize( (size_t)width * rows * layout.m_nToBytes );
	for ( int y = 0; y < rows; y++ )
	{
		uint8_t *pTo = &s_Converted[(size_t)y * width * layout.m_nToBytes];
		if ( layout.m_pConvert )
			layout.m_pConvert( pData + (size_t)y * stride, pTo, width );
		else
			memcpy( pTo, pData + (size_t)y * stride, rowBytes );
	}
	return s_Converted.data();
}

void Web_glTexImage2D( GLenum target, GLint level, GLint internal, GLsizei width, GLsizei height, GLint, GLenum, GLenum type, const GLvoid *pData )
{
	CWait wait( WAIT_TEXTURES );
	Texture_t &texture = TextureAt( target );
	Layout_t layout = FindLayout( internal, type );
	Describe( texture, internal, level, width, height );
	BindName( texture, texture.Name() );
	if ( pData && layout.m_pConvert )
		pData = Convert( layout, (const uint8_t *)pData, width, height, width * layout.m_nFromBytes, width * layout.m_nFromBytes );
	else if ( !pData && texture.m_bOpaque && layout.m_nToBytes == 4 )
	{
		s_Converted.assign( (size_t)width * height * 4, 0 );
		for ( size_t i = 3; i < s_Converted.size(); i += 4 )
			s_Converted[i] = 255;
		pData = s_Converted.data();
	}
	glPixelStorei( GL_UNPACK_ALIGNMENT, 1 );
	glTexImage2D( target, level, layout.m_internal, width, height, 0, layout.m_format, layout.m_type, pData );
	if ( texture.m_bDepth )
		SetFilters( texture );
	CountBytes( texture, target, level, (int64_t)width * height * layout.m_nToBytes );
}

void Web_glTexSubImage2D( GLenum target, GLint level, GLint x, GLint y, GLsizei width, GLsizei height, GLenum, GLenum type, const GLvoid *pData )
{
	CWait wait( WAIT_TEXTURES );
	Texture_t &texture = TextureAt( target );
	Layout_t layout = FindLayout( texture.m_internal, type );
	int stride = ( s_nRowLength ? s_nRowLength : width ) * layout.m_nFromBytes;
	const uint8_t *pFirst = (const uint8_t *)pData + s_nSkipRows * stride + s_nSkipPixels * layout.m_nFromBytes;
	BindName( texture, texture.Name() );
	glPixelStorei( GL_UNPACK_ALIGNMENT, 1 );
	glTexSubImage2D( target, level, x, y, width, height, layout.m_format, layout.m_type,
		Convert( layout, pFirst, width, height, stride, width * layout.m_nFromBytes ) );
}

void Web_glTexImage3D( GLenum target, GLint level, GLint internal, GLsizei width, GLsizei height, GLsizei depth, GLint, GLenum, GLenum type, const GLvoid *pData )
{
	CWait wait( WAIT_TEXTURES );
	Texture_t &texture = TextureAt( target );
	Layout_t layout = FindLayout( internal, type );
	Describe( texture, internal, level, width, height );
	BindName( texture, texture.Name() );
	if ( pData && layout.m_pConvert )
		pData = Convert( layout, (const uint8_t *)pData, width, height * depth, width * layout.m_nFromBytes, width * layout.m_nFromBytes );
	glPixelStorei( GL_UNPACK_ALIGNMENT, 1 );
	glTexImage3D( target, level, layout.m_internal, width, height, depth, 0, layout.m_format, layout.m_type, pData );
	CountBytes( texture, target, level, (int64_t)width * height * depth * layout.m_nToBytes );
}

void Web_glCompressedTexImage2D( GLenum target, GLint level, GLenum internal, GLsizei width, GLsizei height, GLint, GLsizei size, const GLvoid *pData )
{
	CWait wait( WAIT_TEXTURES );
	Texture_t &texture = TextureAt( target );
	Describe( texture, internal, level, width, height );
	BindName( texture, texture.Name() );
	glCompressedTexImage2D( target, level, internal, width, height, 0, size, pData );
	CountBytes( texture, target, level, size );
}

void Web_glGetTexImage( GLenum target, GLint level, GLenum format, GLenum type, GLvoid *pData )
{
	CWait wait( WAIT_TEXTURES );
	Texture_t &texture = TextureAt( target );
	if ( format != GL_BGRA || type != GL_UNSIGNED_INT_8_8_8_8_REV || target == GL_TEXTURE_3D )
	{
		WARN_ONCE( "reading back a texture (target %x, level %d, format %x, type %x) does nothing", target, level, format, type );
		return;
	}
	static GLuint s_Framebuffer;
	if ( !s_Framebuffer )
		glGenFramebuffers( 1, &s_Framebuffer );
	int width = std::max( texture.m_nWidth >> level, 1 ), height = std::max( texture.m_nHeight >> level, 1 );
	glBindFramebuffer( GL_READ_FRAMEBUFFER, s_Framebuffer );
	// both encodings store the same bytes, and reading does not decode them
	glFramebufferTexture2D( GL_READ_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, target, texture.Name(), level );
	glPixelStorei( GL_PACK_ALIGNMENT, 1 );
	glReadPixels( 0, 0, width, height, GL_RGBA, GL_UNSIGNED_BYTE, pData );
	SwapRedBlue< false >( (const uint8_t *)pData, (uint8_t *)pData, width * height );
	ForgetRealFramebuffers();
}

void SwitchEncoding( Texture_t &texture, bool bKeepPicture )
{
	ScopedTime timeSwitch( g_GLStats.m_flTimes[T_SWITCH] );
	GLuint from = texture.Name();
	bool bToSRGB = texture.m_bStoredSRGB = !texture.m_bStoredSRGB;
	if ( !texture.m_names[bToSRGB] )
	{
		glGenTextures( 1, &texture.m_names[bToSRGB] );
		BindName( texture, texture.Name() );
		glTexImage2D( GL_TEXTURE_2D, 0, bToSRGB ? GL_SRGB8_ALPHA8 : GL_RGBA8, texture.m_nWidth, texture.m_nHeight, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL );
		for ( auto &param : texture.m_params )
			glTexParameteri( GL_TEXTURE_2D, param.first, param.second );
		CountBytes( texture, GL_NONE, 0, (int64_t)texture.m_nWidth * texture.m_nHeight * 4 );		// the other encoding
	}
	g_GLStats.m_nEncodingSwitches++;
	if ( !bKeepPicture )
		return;
	static GLuint s_Framebuffer;
	if ( !s_Framebuffer )
		glGenFramebuffers( 1, &s_Framebuffer );
	glBindFramebuffer( GL_DRAW_FRAMEBUFFER, s_Framebuffer );
	glFramebufferTexture2D( GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, texture.Name(), 0 );
	float source[4] = { 0, 0, 1, 1 };
	int dest[4] = { 0, 0, texture.m_nWidth, texture.m_nHeight };
	// webgl decodes and encodes on the way, so the stored bytes stay the same only if the shader undoes one of them
	CopyRect( from, source, dest, false, bToSRGB ? COPY_TO_LINEAR : COPY_TO_SRGB, false );
	ForgetRealFramebuffers();
}
