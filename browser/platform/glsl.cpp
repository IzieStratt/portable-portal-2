// rewrites the glsl 1.20 from togl's shader translator as the glsl es 3.00 that webgl 2 takes. it also adds what webgl has
// no switch for: the alpha test, clip planes, srgb decoding for each sampler and blue-first vertex colors

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gl.h"

static void Replace( std::string &text, const char *pFrom, const char *pTo )
{
	size_t length = strlen( pFrom ), added = strlen( pTo );
	for ( size_t at = 0; ( at = text.find( pFrom, at ) ) != std::string::npos; at += added )
		text.replace( at, length, pTo );
}

static bool Has( const std::string &text, const char *pWhat )
{
	return text.find( pWhat ) != std::string::npos;
}

static std::string Format( const char *pFormat, ... )
{
	char buffer[1024];
	va_list args;
	va_start( args, pFormat );
	vsnprintf( buffer, sizeof( buffer ), pFormat, args );
	va_end( args );
	return buffer;
}

static int ArraySize( const std::string &text, const char *pDeclaration )
{
	size_t at = text.find( pDeclaration );
	return at == std::string::npos ? 0 : atoi( text.c_str() + at + strlen( pDeclaration ) );
}

// removes "<prefix><number>;" lines and returns the numbers as bits
static uint32_t TakeDeclarations( std::string &text, const char *pPrefix )
{
	uint32_t bits = 0;
	for ( size_t at = 0; ( at = text.find( pPrefix, at ) ) != std::string::npos; )
	{
		bits |= 1u << atoi( text.c_str() + at + strlen( pPrefix ) );
		text.erase( at, text.find( ';', at ) + 1 - at );
	}
	return bits;
}

static void AddAtEnd( std::string &text, const std::string &statements )
{
	text.insert( text.rfind( '}' ), statements );
}

static void AddAtStart( std::string &text, const std::string &statements )
{
	text.insert( text.find( '{', text.find( "void main" ) ) + 1, "\n" + statements );
}

// without clip distances, the pixel shader drops what is behind a plane
static const char *ClipName() { return g_bClipDistances ? "gl_ClipDistance" : "clipDistance"; }

void ParseShader( Shader_t &shader )
{
	std::string &text = shader.m_body = shader.m_source;
	// drop #version and #extension, which only the first lines hold
	for ( size_t at; ( at = text.find( '#' ) ) != std::string::npos; )
		text.erase( at, text.find( '\n', at ) - at );

	bool bVertex = shader.m_type == GL_VERTEX_SHADER;
	shader.m_nFloats = ArraySize( text, bVertex ? "uniform vec4 vc[" : "uniform vec4 pc[" );
	shader.m_nBones = ArraySize( text, "uniform vec4 vcbones[" );
	shader.m_bInt0 = Has( text, "uniform int i0 " );
	shader.m_bools = 0;
	for ( int i = 0; i < 32; i++ )
	{
		if ( Has( text, Format( bVertex ? "uniform bool b%d;" : "uniform bool fb%d;", i ).c_str() ) )
			shader.m_bools |= 1u << i;
	}
	shader.m_varyings = TakeDeclarations( text, "centroid varying vec4 oT" );
	shader.m_varyings |= TakeDeclarations( text, "varying vec4 oT" );

	Replace( text, bVertex ? "gl_FrontSecondaryColor" : "gl_SecondaryColor", "oColor1" );
	Replace( text, bVertex ? "gl_FrontColor" : "gl_Color", "oColor0" );
	shader.m_colors = Has( text, "oColor0" ) | Has( text, "oColor1" ) << 1;

	if ( bVertex )
	{
		std::string swizzles;
		for ( int i = 0; i < 16; i++ )
		{
			std::string declaration = Format( "attribute vec4 v%d;", i );
			size_t at = text.find( declaration );
			if ( at == std::string::npos )
				continue;
			text.replace( at, declaration.size(), Format( "layout( location = %d ) in vec4 attrib%d;", i, i ) );
			swizzles += Format( "vec4 v%d = ( blueFirst & %d ) != 0 ? attrib%d.bgra : attrib%d;\n", i, 1 << i, i, i );
		}
		AddAtStart( text, swizzles );
		// nothing reads this one. fog comes from the pixel shaders
		if ( Has( text, "gl_FogFragCoord" ) )
			{
			AddAtStart( text, "float gl_FogFragCoord;\n" );
			Replace( text, "gl_FogFragCoord", "fogCoordinate" );
		}
		if ( Has( text, "gl_ClipVertex" ) )
		{
			Replace( text, "gl_ClipVertex", "vec4 clipVertex" );
			AddAtEnd( text, Format( "%s[0] = dot( clipVertex, clipPlane[0] );\n%s[1] = dot( clipVertex, clipPlane[1] );\n", ClipName(), ClipName() ) );
		}
		// opengl clamps these two outputs
		for ( int i = 0; i < 2; i++ )
		{
			if ( shader.m_colors & 1 << i )
				AddAtEnd( text, Format( "oColor%d = clamp( oColor%d, 0.0, 1.0 );\n", i, i ) );
		}
		return;
	}

	Replace( text, "gl_FragColor", "fragData0" );
	std::string helpers;
	for ( int i = 0; i < 4; i++ )
		Replace( text, Format( "gl_FragData[%d]", i ).c_str(), Format( "fragData%d", i ).c_str() );
	for ( int i = 0; i < 4; i++ )
	{
		if ( i == 0 || Has( text, Format( "fragData%d", i ).c_str() ) )
			helpers += Format( "layout( location = %d ) out vec4 fragData%d;\n", i, i );
	}

	shader.m_samplers = 0;
	static const char *s_pTypes[TARGET_COUNT] = { "sampler2D", "sampler3D", "samplerCube" };
	static const char *s_pCoordinates[TARGET_COUNT] = { "vec2", "vec3", "vec3" };
	for ( int i = 0; i < 16; i++ )
	{
		if ( Has( text, Format( "uniform sampler2DShadow sampler%d;", i ).c_str() ) )
			shader.m_shadowSamplers |= 1u << i;
		for ( int target = 0; target < TARGET_COUNT; target++ )
		{
			size_t at = text.find( Format( "uniform %s sampler%d;", s_pTypes[target], i ) );
			if ( at == std::string::npos )
				continue;
			shader.m_samplers |= 1u << i;
			shader.m_samplerTarget[i] = target;
			at = text.find( ';', at ) + 1;
			const char *pCoordinate = s_pCoordinates[target];
			std::string reads = Format( "\nvec4 read%d( %s at ) { return decode( texture( sampler%d, at ), %d ); }\n", i, pCoordinate, i, 1 << i );
			reads += Format( "vec4 readLod%d( %s at, float lod ) { return decode( textureLod( sampler%d, at, lod ), %d ); }\n", i, pCoordinate, i, 1 << i );
			if ( target == TARGET_2D )
				reads += Format( "vec4 readProj%d( vec4 at ) { return decode( textureProj( sampler%d, at ), %d ); }\n", i, i, 1 << i );
			text.insert( at, reads );
		}
		for ( const char *pRead : { "texture2D", "texture3D", "textureCube" } )
			Replace( text, Format( "%s( sampler%d,", pRead, i ).c_str(), Format( "read%d(", i ).c_str() );
		Replace( text, Format( "texture2DLod( sampler%d,", i ).c_str(), Format( "readLod%d(", i ).c_str() );
		Replace( text, Format( "texture2DProj( sampler%d,", i ).c_str(), Format( "readProj%d(", i ).c_str() );
	}
	text = helpers + text;
}

static std::string Varyings( const char *pDirection, uint32_t varyings, uint32_t colors )
{
	std::string text;
	for ( int i = 0; i < 32; i++ )
	{
		if ( varyings & 1u << i )
			text += Format( "%s vec4 oT%d;\n", pDirection, i );
	}
	for ( int i = 0; i < 2; i++ )
	{
		if ( colors & 1u << i )
			text += Format( "%s vec4 oColor%d;\n", pDirection, i );
	}
	return text;
}

std::string VertexText( const Shader_t &vertex, const Shader_t &fragment )
{
	// opengl gives an undefined value to an input that the vertex shader never writes, and webgl refuses to link
	std::string body = vertex.m_body, unwritten;
	uint32_t missing = fragment.m_varyings & ~vertex.m_varyings, missingColors = fragment.m_colors & ~vertex.m_colors;
	for ( int i = 0; i < 32; i++ )
	{
		if ( missing & 1u << i )
			unwritten += Format( "oT%d = vec4( 0.0 );\n", i );
		if ( missingColors & 1u << i )
			unwritten += Format( "oColor%d = vec4( 0.0 );\n", i );
	}
	AddAtStart( body, unwritten );
	if ( !g_bClipDistances )
		AddAtStart( body, "clipDistance = vec2( 0.0 );\n" );
	return std::string( "#version 300 es\n" ) + ( g_bClipDistances ? "#extension GL_ANGLE_clip_cull_distance : require\n" : "" ) +
		"precision highp float;\nprecision highp int;\nuniform int blueFirst;\nuniform vec4 clipPlane[2];\n" +
		( g_bClipDistances ? "out highp float gl_ClipDistance[2];\n" : "out vec2 clipDistance;\n" ) +
		Varyings( "out", vertex.m_varyings | fragment.m_varyings, vertex.m_colors | fragment.m_colors ) + body;
}

std::string FragmentText( const Shader_t &fragment, GLenum alphaFunc )
{
	static const char *s_pOperators[] = { "false", "<", "==", "<=", ">", "!=", ">=", "true" };
	std::string body = fragment.m_body, end;
	if ( !g_bClipDistances )
		end = "if ( min( clipDistance.x, clipDistance.y ) < 0.0 ) discard;\n";
	if ( alphaFunc == GL_NEVER )
		end += "discard;\n";
	else if ( alphaFunc != GL_ALWAYS )
		end += Format( "if ( !( fragData0.a %s alphaRef ) ) discard;\n", s_pOperators[alphaFunc - GL_NEVER] );
	for ( int i = 0; i < 4; i++ )
	{
		if ( Has( body, Format( "out vec4 fragData%d", i ).c_str() ) )
			end += Format( "if ( outputMode == 1 ) fragData%d.rgb = toLinear( clamp( fragData%d.rgb, 0.0, 1.0 ) );\n"
				"else if ( outputMode == 2 ) fragData%d.rgb = toSRGB( clamp( fragData%d.rgb, 0.0, 1.0 ) );\n", i, i, i, i );
	}
	AddAtEnd( body, end );
	return "#version 300 es\nprecision highp float;\nprecision highp int;\nprecision highp sampler2D;\nprecision highp sampler3D;\n"
		"precision highp samplerCube;\nprecision highp sampler2DShadow;\n"
		"uniform float alphaRef;\nuniform int outputMode;\nuniform ivec2 samplerModes;\n"
		"vec3 toLinear( vec3 c ) { return mix( pow( ( c + 0.055 ) / 1.055, vec3( 2.4 ) ), c / 12.92, lessThanEqual( c, vec3( 0.04045 ) ) ); }\n"
		"vec3 toSRGB( vec3 c ) { return mix( 1.055 * pow( c, vec3( 1.0 / 2.4 ) ) - 0.055, c * 12.92, lessThanEqual( c, vec3( 0.0031308 ) ) ); }\n"
		"vec4 decode( vec4 c, int bit )\n{\n"
		"if ( ( samplerModes.x & bit ) != 0 ) c.rgb = toLinear( c.rgb );\n"
		"else if ( ( samplerModes.y & bit ) != 0 ) c.rgb = toSRGB( c.rgb );\nreturn c;\n}\n"
		"vec4 shadow2D( sampler2DShadow s, vec3 at ) { float lit = texture( s, at ); return vec4( lit, lit, lit, 1.0 ); }\n"
		"vec4 shadow2DLod( sampler2DShadow s, vec3 at, float lod ) { float lit = textureLod( s, at, lod ); return vec4( lit, lit, lit, 1.0 ); }\n" +
		std::string( g_bClipDistances ? "" : "in vec2 clipDistance;\n" ) + Varyings( "in", fragment.m_varyings, fragment.m_colors ) + body;
}
