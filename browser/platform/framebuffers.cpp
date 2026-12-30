// framebuffers. attachments are applied when something is drawn, because a render target can change to its other texture

#include <stdio.h>
#include <string.h>
#include <algorithm>
#include <map>
#include "gl.h"

static std::vector< Framebuffer_t * > s_Framebuffers = { new Framebuffer_t() };
static GLuint s_nDraw, s_nRead;
static GLuint s_nRealDraw, s_nRealRead;

static const GLenum s_Points[6] = { GL_COLOR_ATTACHMENT0, GL_COLOR_ATTACHMENT1, GL_COLOR_ATTACHMENT2, GL_COLOR_ATTACHMENT3,
	GL_DEPTH_ATTACHMENT, GL_STENCIL_ATTACHMENT };

Framebuffer_t &DrawFramebuffer() { return *s_Framebuffers[s_nDraw]; }

void Web_glBindFramebuffer( GLenum target, GLuint name )
{
	if ( target != GL_READ_FRAMEBUFFER )
		s_nDraw = name;
	if ( target != GL_DRAW_FRAMEBUFFER )
		s_nRead = name;
}

void Web_glGenFramebuffers( GLsizei count, GLuint *pNames )
{
	glGenFramebuffers( count, pNames );
	for ( int i = 0; i < count; i++ )
	{
		if ( pNames[i] >= s_Framebuffers.size() )
			s_Framebuffers.resize( pNames[i] + 64 );
		Framebuffer_t *pFramebuffer = s_Framebuffers[pNames[i]] = new Framebuffer_t();
		pFramebuffer->m_name = pNames[i];
		pFramebuffer->m_nDrawBuffers = 1;
		pFramebuffer->m_drawBuffers[0] = GL_COLOR_ATTACHMENT0;
	}
}

void Web_glDeleteFramebuffers( GLsizei count, const GLuint *pNames )
{
	for ( int i = 0; i < count; i++ )
	{
		if ( !pNames[i] || !s_Framebuffers[pNames[i]] )
			continue;
		glDeleteFramebuffers( 1, &pNames[i] );
		delete s_Framebuffers[pNames[i]];
		s_Framebuffers[pNames[i]] = NULL;
		for ( GLuint *pBound : { &s_nDraw, &s_nRead, &s_nRealDraw, &s_nRealRead } )
		{
			if ( *pBound == pNames[i] )
				*pBound = 0;
		}
	}
}

static void Attach( GLenum target, GLenum point, const Attachment_t &attachment )
{
	Framebuffer_t &framebuffer = *s_Framebuffers[target == GL_READ_FRAMEBUFFER ? s_nRead : s_nDraw];
	int first = std::find( s_Points, s_Points + 6, point ) - s_Points, last = first;
	if ( point == GL_DEPTH_STENCIL_ATTACHMENT )
		first = 4, last = 5;
	for ( int i = first; i <= last && i < 6; i++ )
	{
		Attachment_t &old = framebuffer.m_attachments[i];
		if ( old.m_texture == attachment.m_texture && old.m_target == attachment.m_target && old.m_nLevel == attachment.m_nLevel )
			continue;
		GLuint real = old.m_real;
		old = attachment;
		old.m_real = real;
		framebuffer.m_dirty |= 1 << i;
	}
}

void Web_glFramebufferTexture2D( GLenum target, GLenum attachment, GLenum textureTarget, GLuint texture, GLint level )
{
	Attach( target, attachment, { textureTarget, texture, level, 0 } );
}

void Web_glFramebufferTexture3D( GLenum, GLenum, GLenum, GLuint texture, GLint, GLint )
{
	if ( texture )
		WARN_ONCE( "drawing into a 3d texture does nothing" );
}

// togl makes renderbuffers only for multisampling, which gl.cpp says does not exist
void Web_glFramebufferRenderbuffer( GLenum, GLenum, GLenum, GLuint ) {}

// webgl refuses a depth buffer of another size than the color, which d3d allows. those draws get a depth buffer of their own
static std::map< std::pair< int, int >, GLuint > s_DepthOfSize;

static GLuint DepthOfSize( int width, int height )
{
	GLuint &name = s_DepthOfSize[{ width, height }];
	if ( !name )
	{
		glGenTextures( 1, &name );
		BindReal( 0, TARGET_2D, name );
		glTexStorage2D( GL_TEXTURE_2D, 1, GL_DEPTH24_STENCIL8, width, height );
		g_GLStats.m_nTextureBytes += (int64_t)width * height * 4;
	}
	return name;
}

void ForgetTexture( GLuint name )
{
	// a new resolution replaces every render target, and the old sizes never come back
	GLuint depth = 0;
	Texture_t *pTexture = FindTexture( name );
	auto found = s_DepthOfSize.find( { pTexture->m_nWidth, pTexture->m_nHeight } );
	if ( found != s_DepthOfSize.end() )
	{
		depth = found->second;
		g_GLStats.m_nTextureBytes -= (int64_t)pTexture->m_nWidth * pTexture->m_nHeight * 4;
		DeleteReal( depth );
		s_DepthOfSize.erase( found );
	}
	for ( Framebuffer_t *pFramebuffer : s_Framebuffers )
	{
		for ( int i = 0; pFramebuffer && i < 6; i++ )
		{
			Attachment_t &attachment = pFramebuffer->m_attachments[i];
			if ( attachment.m_texture == name )
				attachment.m_texture = 0;
			else if ( !depth || attachment.m_real != depth )
				continue;
			pFramebuffer->m_dirty |= 1 << i;
		}
	}
}

Texture_t *ColorTarget( Framebuffer_t &framebuffer )
{
	return FindTexture( framebuffer.m_attachments[0].m_texture );
}

void ApplyFramebuffer( GLenum target )
{
	ScopedTime timeFBO( g_GLStats.m_flTimes[T_FBO] );
	bool bDraw = target == GL_DRAW_FRAMEBUFFER;
	GLuint name = bDraw ? s_nDraw : s_nRead;
	GLuint &real = bDraw ? s_nRealDraw : s_nRealRead;
	if ( real != name )
		glBindFramebuffer( target, name );
	real = name;
	Framebuffer_t &framebuffer = *s_Framebuffers[name];
	Texture_t *pColor = ColorTarget( framebuffer );
	int width = 0, height = 0;
	if ( pColor )
	{
		width = std::max( pColor->m_nWidth >> framebuffer.m_attachments[0].m_nLevel, 1 );
		height = std::max( pColor->m_nHeight >> framebuffer.m_attachments[0].m_nLevel, 1 );
	}
	for ( int i = 0; name && i < 6; i++ )
	{
		Attachment_t &attachment = framebuffer.m_attachments[i];
		Texture_t *pTexture = FindTexture( attachment.m_texture );
		GLuint wanted = pTexture ? pTexture->Name() : 0;
		if ( i >= 4 && wanted && pColor && ( pTexture->m_nWidth != width || pTexture->m_nHeight != height ) )
			wanted = DepthOfSize( width, height );
		if ( attachment.m_real == wanted && !( framebuffer.m_dirty & 1 << i ) )
			continue;
		glFramebufferTexture2D( target, s_Points[i], wanted ? attachment.m_target : GL_TEXTURE_2D, wanted, attachment.m_nLevel );
		attachment.m_real = wanted;
	}
	framebuffer.m_dirty = 0;
	if ( bDraw && name && framebuffer.m_bBuffersDirty )
	{
		GLenum buffers[4];
		int count = 0;
		for ( int i = 0; i < 4; i++ )
		{
			GLenum *pEnd = framebuffer.m_drawBuffers + framebuffer.m_nDrawBuffers;
			bool bUsed = std::find( framebuffer.m_drawBuffers, pEnd, s_Points[i] ) != pEnd && framebuffer.m_attachments[i].m_texture;
			buffers[i] = bUsed ? s_Points[i] : GL_NONE;
			if ( bUsed )
				count = i + 1;
		}
		glDrawBuffers( std::max( count, 1 ), buffers );
		framebuffer.m_bBuffersDirty = false;
	}
}

void ForgetRealFramebuffers() { s_nRealDraw = s_nRealRead = ~0u; }

GLenum Web_glCheckFramebufferStatus( GLenum target )
{
	GLenum real = target == GL_READ_FRAMEBUFFER ? GL_READ_FRAMEBUFFER : GL_DRAW_FRAMEBUFFER;
	ApplyFramebuffer( real );
	return glCheckFramebufferStatus( real );
}

void Web_glDrawBuffers( GLsizei count, const GLenum *pBuffers )
{
	Framebuffer_t &framebuffer = DrawFramebuffer();
	framebuffer.m_nDrawBuffers = count;
	std::copy( pBuffers, pBuffers + count, framebuffer.m_drawBuffers );
	framebuffer.m_bBuffersDirty = true;
}

// togl names the depth attachment here for a depth copy
void Web_glDrawBuffer( GLenum buffer ) { Web_glDrawBuffers( 1, &buffer ); }
void Web_glReadBuffer( GLenum ) {}

void Web_glBlitFramebuffer( GLint sx0, GLint sy0, GLint sx1, GLint sy1, GLint dx0, GLint dy0, GLint dx1, GLint dy1, GLbitfield mask, GLenum filter )
{
	ScopedTime timeBlit( g_GLStats.m_flTimes[T_BLIT] );
	if ( !( mask & GL_COLOR_BUFFER_BIT ) )
	{
		ApplyFramebuffer( GL_READ_FRAMEBUFFER );
		ApplyFramebuffer( GL_DRAW_FRAMEBUFFER );
		glBlitFramebuffer( sx0, sy0, sx1, sy1, dx0, dy0, dx1, dy1, mask, GL_NEAREST );
		return;
	}
	Texture_t *pSource = ColorTarget( *s_Framebuffers[s_nRead] ), *pDest = ColorTarget( DrawFramebuffer() );
	if ( !pSource )
		return;
	// opengl copies the stored bytes. webgl would convert them between a linear and an srgb texture
	bool bWhole = pDest && dx0 == 0 && dy0 == 0 && dx1 == pDest->m_nWidth && dy1 == pDest->m_nHeight;
	if ( pDest && pDest->m_bHasSRGB && pDest->m_bStoredSRGB != pSource->m_bStoredSRGB && bWhole )
		SwitchEncoding( *pDest, false );
	bool bDestSRGB = pDest && pDest->m_bStoredSRGB;
	if ( pDest && bDestSRGB == pSource->m_bStoredSRGB && pDest->m_bOpaque <= pSource->m_bOpaque )
	{
		ApplyFramebuffer( GL_READ_FRAMEBUFFER );
		ApplyFramebuffer( GL_DRAW_FRAMEBUFFER );
		glBlitFramebuffer( sx0, sy0, sx1, sy1, dx0, dy0, dx1, dy1, GL_COLOR_BUFFER_BIT, filter );
		return;
	}
	ApplyFramebuffer( GL_DRAW_FRAMEBUFFER );
	float width = pSource->m_nWidth, height = pSource->m_nHeight;
	float source[4] = { sx0 / width, sy0 / height, sx1 / width, sy1 / height };
	int dest[4] = { dx0, dy0, dx1, dy1 };
	CopyRect( pSource->Name(), source, dest, filter == GL_LINEAR,
		pSource->m_bStoredSRGB == bDestSRGB ? COPY_RAW : bDestSRGB ? COPY_TO_LINEAR : COPY_TO_SRGB,
		pDest && pDest->m_bOpaque );
}
