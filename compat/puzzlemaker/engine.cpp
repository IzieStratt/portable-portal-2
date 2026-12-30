// the engine's interfaces, as the translated Puzzle Maker calls them
#include <stdio.h>
#include <setjmp.h>
#include <unordered_map>
#include <vector>
#include "marshal.h"
#include "engine/ienginesound.h"
#include "tier1/convar.h"
#include "igameevents.h"
#include "bitmap/imageformat.h"
#include "bone_setup.h"
#include "materialsystem/imesh.h"
#include "vgui/iinput.h"
#include "vgui/ilocalize.h"
#include "vgui/isurface.h"
#include "vgui/ischeme.h"
#include "vgui_int.h"
#include "vstdlib/iprocessutils.h"
#include "tier3/tier3.h"
#include "imageutils.h"
extern "C"
{
#include "jpeglib/jpeglib.h"
}
#include "tier0/memdbgon.h"

extern IVEngineClient *engine;
extern IVModelInfoClient *modelinfo;
extern IVModelRender *modelrender;
extern IGameEventManager2 *gameeventmanager;

#define VECTOR( i ) ( *(Vector *)G( A( i ) ) )
#define MATRIX( i ) ( *(VMatrix *)G( A( i ) ) )
#define TEXTURE( i ) PM_Object< ITexture >( A( i ) )
#define MATERIAL( i ) PM_Object< IMaterial >( A( i ) )
#define METHOD( interface, slot, name ) PM_ADAPTER( #interface "#" #slot, interface##_##name )

//-----------------------------------------------------------------------------
// Settings. The library reads a ConVar's value without a call, so it gets a copy
//-----------------------------------------------------------------------------
struct LibraryConVar
{
	uint32_t command[6], setting[1], parent, defaultValue, text;
	int32_t length;
	float number;
	int32_t integer;
	uint32_t rest[9];
};
struct Setting
{
	ConVarRef *ref;
	uint32_t copy;
};
static std::vector< Setting > s_settings;

static void UpdateSetting( const Setting &setting )
{
	LibraryConVar *pCopy = (LibraryConVar *)G( setting.copy );
	pCopy->number = setting.ref->GetFloat();
	pCopy->integer = setting.ref->GetInt();
	pCopy->text = PM_String( pCopy->text, setting.ref->GetString() );
	pCopy->length = (int)strlen( setting.ref->GetString() ) + 1;
}

void PM_UpdateSettings()
{
	for ( size_t i = 0; i < s_settings.size(); i++ )
		UpdateSetting( s_settings[i] );
}

static uint32_t SettingRef( uint32_t self, ConVarRef *pRef )
{
	Setting setting = { pRef, PM_Alloc( sizeof( LibraryConVar ) ) };
	memset( G( setting.copy ), 0, sizeof( LibraryConVar ) );
	LibraryConVar *pCopy = (LibraryConVar *)G( setting.copy );
	pCopy->parent = setting.copy;
	pCopy->setting[0] = G32( PM_Interface( "IConVar", g_pCVar ) );
	UpdateSetting( setting );
	s_settings.push_back( setting );
	G32( self ) = setting.copy + offsetof( LibraryConVar, setting );
	G32( self + 4 ) = setting.copy;
	return self;
}
FN( "??0ConVarRef@@QAE@PBD@Z" ) { c->eax = SettingRef( SELF, new ConVarRef( S( A( 0 ) ) ) ); return 1; }
FN( "??0ConVarRef@@QAE@PBD_N@Z" ) { c->eax = SettingRef( SELF, new ConVarRef( S( A( 0 ) ), BOOLARG( 1 ) ) ); return 2; }
METHOD( IConVar, 1, SetValue )
{
	for ( size_t i = 0; i < s_settings.size(); i++ )
	{
		if ( s_settings[i].copy + offsetof( LibraryConVar, setting ) == SELF )
			s_settings[i].ref->SetValue( (int)A( 0 ) );
	}
	PM_UpdateSettings();
	return 1;
}

//-----------------------------------------------------------------------------
// Drawing
//-----------------------------------------------------------------------------
#define RENDER( slot, name, taken, ... ) \
	METHOD( IMatRenderContext, slot, name ) { PM_Object< IMatRenderContext >( SELF )->name( __VA_ARGS__ ); return taken; }
METHOD( IMatRenderContext, 0, AddRef ) { c->eax = PM_Object< IMatRenderContext >( SELF )->AddRef(); return 0; }
METHOD( IMatRenderContext, 1, Release ) { c->eax = PM_Object< IMatRenderContext >( SELF )->Release(); return 0; }
RENDER( 2, BeginRender, 0 )
RENDER( 3, EndRender, 0 )
RENDER( 9, Bind, 2, MATERIAL( 0 ), NULL )
RENDER( 11, DepthRange, 2, FARG( 0 ), FARG( 1 ) )
RENDER( 12, ClearBuffers, 3, BOOLARG( 0 ), BOOLARG( 1 ), BOOLARG( 2 ) )
// the library measures the screen in the interface's units, and drawing is in pixels
static void ReadScreen( IMatRenderContext *pRenderContext, int x, int y, int nWidth, int nHeight, unsigned char *pData, ImageFormat format )
{
	if ( VGui_GetPixelsPerUnit() == 1.0f )
	{
		pRenderContext->ReadPixels( x, y, nWidth, nHeight, pData, format );
		return;
	}
	int nPixelWidth = nWidth, nPixelHeight = nHeight;
	VGui_UnitsToPixels( x, y, nPixelWidth, nPixelHeight );
	std::vector< unsigned char > pixels( nPixelWidth * nPixelHeight * 4 );
	pRenderContext->ReadPixels( x, y, nPixelWidth, nPixelHeight, pixels.data(), IMAGE_FORMAT_RGBA8888 );
	ImgUtl_StretchRGBAImage( pixels.data(), nPixelWidth, nPixelHeight, pData, nWidth, nHeight );
}
METHOD( IMatRenderContext, 13, ReadPixels ) { ReadScreen( PM_Object< IMatRenderContext >( SELF ), A( 0 ), A( 1 ), A( 2 ), A( 3 ), G( A( 4 ) ), (ImageFormat)A( 5 ) ); return 6; }
RENDER( 20, MatrixMode, 1, (MaterialMatrixMode_t)A( 0 ) )
RENDER( 21, PushMatrix, 0 )
RENDER( 22, PopMatrix, 0 )
RENDER( 24, LoadMatrix, 1, MATRIX( 0 ) )
RENDER( 30, GetMatrix, 2, (MaterialMatrixMode_t)A( 0 ), &MATRIX( 1 ) )
RENDER( 31, LoadIdentity, 0 )
RENDER( 32, Ortho, 12, DoubleArg( &A( 0 ) ), DoubleArg( &A( 2 ) ), DoubleArg( &A( 4 ) ), DoubleArg( &A( 6 ) ), DoubleArg( &A( 8 ) ), DoubleArg( &A( 10 ) ) )
RENDER( 33, PerspectiveX, 8, DoubleArg( &A( 0 ) ), DoubleArg( &A( 2 ) ), DoubleArg( &A( 4 ) ), DoubleArg( &A( 6 ) ) )
METHOD( IMatRenderContext, 34, PickMatrix )
{
	int area[4];
	for ( int i = 0; i < 4; i++ )
		area[i] = RoundFloatToInt( (int)A( i ) * VGui_GetPixelsPerUnit() );
	PM_Object< IMatRenderContext >( SELF )->PickMatrix( area[0], area[1], area[2], area[3] );
	return 4;
}
RENDER( 35, Rotate, 4, FARG( 0 ), FARG( 1 ), FARG( 2 ), FARG( 3 ) )
RENDER( 36, Translate, 3, FARG( 0 ), FARG( 1 ), FARG( 2 ) )
METHOD( IMatRenderContext, 39, GetViewport )
{
	int bounds[4];
	PM_Object< IMatRenderContext >( SELF )->GetViewport( bounds[0], bounds[1], bounds[2], bounds[3] );
	for ( int i = 0; i < 4; i++ )
		*(int *)G( A( i ) ) = VGui_PixelsToUnits( bounds[i] );
	return 4;
}
RENDER( 41, FlipCullMode, 0 )
RENDER( 44, FogMode, 1, (MaterialFogMode_t)A( 0 ) )
RENDER( 45, FogStart, 1, FARG( 0 ) )
RENDER( 46, FogEnd, 1, FARG( 0 ) )
RENDER( 51, FogColor3ub, 3, A( 0 ), A( 1 ), A( 2 ) )
METHOD( IMatRenderContext, 67, SelectionMode ) { c->eax = PM_Object< IMatRenderContext >( SELF )->SelectionMode( BOOLARG( 0 ) ); return 1; }
RENDER( 68, SelectionBuffer, 2, (unsigned int *)G( A( 0 ) ), A( 1 ) )
RENDER( 69, ClearSelectionNames, 0 )
RENDER( 70, LoadSelectionName, 1, A( 0 ) )
RENDER( 71, PushSelectionName, 1, A( 0 ) )
RENDER( 72, PopSelectionName, 0 )
RENDER( 73, ClearColor3ub, 3, A( 0 ), A( 1 ), A( 2 ) )
RENDER( 75, OverrideDepthEnable, 3, BOOLARG( 0 ), BOOLARG( 1 ), BOOLARG( 2 ) )
RENDER( 84, SetFlashlightMode, 1, BOOLARG( 0 ) )
METHOD( IMatRenderContext, 105, DrawScreenSpaceRectangle )
{
	int x = A( 1 ), y = A( 2 ), nWidth = A( 3 ), nHeight = A( 4 ), nTextureWidth = A( 9 ), nTextureHeight = A( 10 );
	float flLeft = FARG( 5 ), flTop = FARG( 6 ), flRight = FARG( 7 ), flBottom = FARG( 8 );
	if ( VGui_GetPixelsPerUnit() != 1.0f )
	{
		// the texture is a copy of the screen. right and bottom are the last texels, not the edges
		VGui_UnitsToPixels( x, y, nWidth, nHeight );
		float flScaleX = (float)nWidth / A( 3 ), flScaleY = (float)nHeight / A( 4 );
		flLeft *= flScaleX;
		flTop *= flScaleY;
		flRight = ( flRight + 1 ) * flScaleX - 1;
		flBottom = ( flBottom + 1 ) * flScaleY - 1;
		nTextureWidth = RoundFloatToInt( nTextureWidth * flScaleX );
		nTextureHeight = RoundFloatToInt( nTextureHeight * flScaleY );
	}
	PM_Object< IMatRenderContext >( SELF )->DrawScreenSpaceRectangle( MATERIAL( 0 ), x, y, nWidth, nHeight, flLeft, flTop, flRight, flBottom,
		nTextureWidth, nTextureHeight, NULL, A( 12 ), A( 13 ) );
	return 14;
}
RENDER( 107, PushRenderTargetAndViewport, 6, TEXTURE( 0 ), TEXTURE( 1 ), A( 2 ), A( 3 ), A( 4 ), A( 5 ) )
RENDER( 111, PopRenderTargetAndViewport, 0 )
RENDER( 113, CopyRenderTargetToTextureEx, 4, TEXTURE( 0 ), A( 1 ), (Rect_t *)SN( A( 2 ) ), (Rect_t *)SN( A( 3 ) ) )
METHOD( IMatRenderContext, 130, SetFlashlightStateEx )
{
	FlashlightState_t state;
	PM_ReadFlashlight( A( 0 ), state );
	PM_Object< IMatRenderContext >( SELF )->SetFlashlightStateEx( state, MATRIX( 1 ), TEXTURE( 2 ) );
	return 3;
}
RENDER( 147, SetShadowDepthBiasFactors, 2, FARG( 0 ), FARG( 1 ) )

// IMesh starts with an IVertexBuffer, and has an IIndexBuffer after it
METHOD( IMatRenderContext, 57, GetDynamicMesh )
{
	IMesh *pMesh = PM_Object< IMatRenderContext >( SELF )->GetDynamicMesh( BOOLARG( 0 ), PM_Object< IMesh >( A( 1 ) ), PM_Object< IMesh >( A( 2 ) ), MATERIAL( 3 ) );
	c->eax = PM_Interface( "IMesh", pMesh );
	if ( pMesh )
		G32( c->eax + 4 ) = G32( PM_Interface( "IIndexBuffer", pMesh ) );
	return 4;
}
METHOD( IMesh, 2, IsDynamic ) { c->eax = static_cast< IVertexBuffer * >( PM_Object< IMesh >( SELF ) )->IsDynamic(); return 0; }
METHOD( IMesh, 4, EndCastBuffer ) { static_cast< IVertexBuffer * >( PM_Object< IMesh >( SELF ) )->EndCastBuffer(); return 0; }
METHOD( IIndexBuffer, 2, IsDynamic ) { c->eax = static_cast< IIndexBuffer * >( PM_Object< IMesh >( SELF - 4 ) )->IsDynamic(); return 0; }
METHOD( IIndexBuffer, 4, EndCastBuffer ) { static_cast< IIndexBuffer * >( PM_Object< IMesh >( SELF - 4 ) )->EndCastBuffer(); return 0; }
METHOD( IMesh, 10, SetPrimitiveType ) { PM_Object< IMesh >( SELF )->SetPrimitiveType( (MaterialPrimitiveType_t)A( 0 ) ); return 1; }
METHOD( IMesh, 12, Draw ) { PM_Object< IMesh >( SELF )->Draw( (int)A( 0 ), (int)A( 1 ) ); return 2; }
METHOD( IMesh, 15, Spew ) { return 3; }

struct LibraryMeshDesc
{
	int32_t sizes[18];
	int32_t vertexSize, compression, boneWeights;
	uint32_t position, boneWeight, boneIndex, normal, color, specular, texCoord[8], tangentS, tangentT, wrinkle, userData;
	int32_t firstVertex;
	uint32_t vertexOffset, indices, indexOffset, firstIndex, indexSize;
};
COMPILE_TIME_ASSERT( sizeof( LibraryMeshDesc ) == 180 );

// the library writes its vertices into its own memory, and unlocking copies them to the real mesh
static struct
{
	MeshDesc_t desc;
	unsigned char *pVertices;
	uint32_t vertices, verticesSize, indices, indicesSize, unused;
} s_lock;

static uint32_t Scratch( uint32_t &va, uint32_t &nOldSize, uint32_t nSize )
{
	if ( nSize > nOldSize )
	{
		PM_Free( va );
		va = PM_Alloc( nSize );
		nOldSize = nSize;
	}
	return va;
}

METHOD( IMesh, 17, LockMesh )
{
	MeshDesc_t &desc = s_lock.desc;
	int nVertices = (int)A( 0 ), nIndices = (int)A( 1 );
	PM_Object< IMesh >( SELF )->LockMesh( nVertices, nIndices, desc, (MeshBuffersAllocationSettings_t *)SN( A( 3 ) ) );
	LibraryMeshDesc *pOut = (LibraryMeshDesc *)G( A( 2 ) );
	COMPILE_TIME_ASSERT( offsetof( MeshDesc_t, m_pPosition ) == sizeof( pOut->sizes ) + 12 + ( sizeof( void * ) == 8 ? 4 : 0 ) );
	memcpy( pOut, &desc, offsetof( LibraryMeshDesc, position ) );

	const void *fields[] = { desc.m_pPosition, desc.m_pBoneWeight, desc.m_pBoneMatrixIndex, desc.m_pNormal, desc.m_pColor, desc.m_pSpecular,
		desc.m_pTexCoord[0], desc.m_pTexCoord[1], desc.m_pTexCoord[2], desc.m_pTexCoord[3], desc.m_pTexCoord[4], desc.m_pTexCoord[5],
		desc.m_pTexCoord[6], desc.m_pTexCoord[7], desc.m_pTangentS, desc.m_pTangentT, desc.m_pWrinkle, desc.m_pUserData };
	// a field that the vertex format lacks has no size, and a pointer to memory that nothing reads
	const int sizes[] = { desc.m_VertexSize_Position, desc.m_VertexSize_BoneWeight, desc.m_VertexSize_BoneMatrixIndex, desc.m_VertexSize_Normal,
		desc.m_VertexSize_Color, desc.m_VertexSize_Specular, desc.m_VertexSize_TexCoord[0], desc.m_VertexSize_TexCoord[1], desc.m_VertexSize_TexCoord[2],
		desc.m_VertexSize_TexCoord[3], desc.m_VertexSize_TexCoord[4], desc.m_VertexSize_TexCoord[5], desc.m_VertexSize_TexCoord[6],
		desc.m_VertexSize_TexCoord[7], desc.m_VertexSize_TangentS, desc.m_VertexSize_TangentT, desc.m_VertexSize_Wrinkle, desc.m_VertexSize_UserData };
	s_lock.pVertices = NULL;
	for ( int i = 0; i < ARRAYSIZE( fields ); i++ )
	{
		if ( sizes[i] && ( !s_lock.pVertices || fields[i] < s_lock.pVertices ) )
			s_lock.pVertices = (unsigned char *)fields[i];
	}
	if ( !s_lock.unused )
		s_lock.unused = PM_Alloc( 256 );
	Scratch( s_lock.vertices, s_lock.verticesSize, MAX( nVertices, 0 ) * desc.m_ActualVertexSize + 64 );
	for ( int i = 0; i < ARRAYSIZE( fields ); i++ )
		( &pOut->position )[i] = sizes[i] ? s_lock.vertices + (uint32_t)( (unsigned char *)fields[i] - s_lock.pVertices ) : s_lock.unused;
	pOut->firstVertex = desc.m_nFirstVertex;
	pOut->vertexOffset = desc.VertexDesc_t::m_nOffset;
	pOut->indices = desc.m_nIndexSize ? Scratch( s_lock.indices, s_lock.indicesSize, MAX( nIndices, 0 ) * 2 + 64 ) : s_lock.unused;
	pOut->indexOffset = desc.IndexDesc_t::m_nOffset;
	pOut->firstIndex = desc.m_nFirstIndex;
	pOut->indexSize = desc.m_nIndexSize;
	return 4;
}

METHOD( IMesh, 20, UnlockMesh )
{
	MeshDesc_t &desc = s_lock.desc;
	int nVertices = (int)A( 0 ), nIndices = (int)A( 1 );
	if ( s_lock.pVertices && nVertices > 0 )
	{
#ifdef OPENGL_SWAP_COLORS
		// retail puts blue first in a color, and this build of the engine wants red
		for ( int i = 0; i < 2; i++ )
		{
			const unsigned char *pColors = i ? desc.m_pSpecular : desc.m_pColor;
			int nSize = i ? desc.m_VertexSize_Specular : desc.m_VertexSize_Color;
			unsigned char *pColor = nSize ? G( s_lock.vertices ) + ( pColors - s_lock.pVertices ) : NULL;
			for ( int j = 0; pColor && j < nVertices; j++, pColor += nSize )
				V_swap( pColor[0], pColor[2] );
		}
#endif
		memcpy( s_lock.pVertices, G( s_lock.vertices ), nVertices * desc.m_ActualVertexSize );
	}
	if ( desc.m_nIndexSize && nIndices > 0 )
		memcpy( desc.m_pIndices, G( s_lock.indices ), nIndices * sizeof( unsigned short ) );
	PM_Object< IMesh >( SELF )->UnlockMesh( nVertices, nIndices, desc );
	return 3;
}

METHOD( IMaterial, 27, AlphaModulate ) { PM_Object< IMaterial >( SELF )->AlphaModulate( FARG( 0 ) ); return 1; }
METHOD( IMaterial, 28, ColorModulate ) { PM_Object< IMaterial >( SELF )->ColorModulate( FARG( 0 ), FARG( 1 ), FARG( 2 ) ); return 3; }
METHOD( IMaterialSystem, 81, CreateMaterial )
{
	KeyValues *pKeyValues = PM_HostKeyValues( A( 1 ) );
	PM_ForgetKeyValues( pKeyValues );
	c->eax = PM_Interface( "IMaterial", materials->CreateMaterial( S( A( 0 ) ), pKeyValues ) );
	return 2;
}
METHOD( IMaterialSystem, 113, GetRenderContext ) { c->eax = PM_Interface( "IMatRenderContext", materials->GetRenderContext() ); return 0; }

// a reference in the library holds the 32-bit block, and one count on the real object
static uint32_t HoldMaterial( CMaterialReference &reference )
{
	IMaterial *pMaterial = reference;
	if ( pMaterial )
		pMaterial->IncrementReferenceCount();
	return PM_Interface( "IMaterial", pMaterial );
}
static void DropMaterial( uint32_t self )
{
	if ( IMaterial *pMaterial = PM_Object< IMaterial >( G32( self ) ) )
		pMaterial->DecrementReferenceCount();
	G32( self ) = 0;
}
FN( "??0CMaterialReference@@QAE@PBD0_N@Z" )
{
	CMaterialReference reference( SN( A( 0 ) ), SN( A( 1 ) ), BOOLARG( 2 ) );
	G32( SELF ) = HoldMaterial( reference );
	c->eax = SELF;
	return 3;
}
FN( "??1CMaterialReference@@QAE@XZ" ) { DropMaterial( SELF ); return 0; }
FN( "?Init@CMaterialReference@@QAEXPAVIMaterial@@@Z" )
{
	CMaterialReference reference;
	reference.Init( MATERIAL( 0 ) );
	DropMaterial( SELF );
	G32( SELF ) = HoldMaterial( reference );
	return 1;
}
FN( "?Init@CMaterialReference@@QAEXPBD0PAVKeyValues@@@Z" )
{
	CMaterialReference reference;
	KeyValues *pKeyValues = PM_HostKeyValues( A( 2 ) );
	PM_ForgetKeyValues( pKeyValues );
	reference.Init( S( A( 0 ) ), SN( A( 1 ) ), pKeyValues );
	DropMaterial( SELF );
	G32( SELF ) = HoldMaterial( reference );
	return 3;
}
FN( "??4CMaterialReference@@QAEABV0@ABV0@@Z" )
{
	uint32_t material = G32( A( 0 ) );
	if ( IMaterial *pMaterial = PM_Object< IMaterial >( material ) )
		pMaterial->IncrementReferenceCount();
	DropMaterial( SELF );
	G32( SELF ) = material;
	c->eax = SELF;
	return 1;
}
FN( "?Shutdown@CMaterialReference@@QAEX_N@Z" )
{
	IMaterial *pMaterial = PM_Object< IMaterial >( G32( SELF ) );
	DropMaterial( SELF );
	if ( pMaterial && BOOLARG( 0 ) )
		pMaterial->DeleteIfUnreferenced();
	return 1;
}
FN( "??0CTextureReference@@QAE@XZ" ) { G32( SELF ) = 0; c->eax = SELF; return 0; }
static void DropTexture( uint32_t self )
{
	if ( ITexture *pTexture = PM_Object< ITexture >( G32( self ) ) )
		pTexture->DecrementReferenceCount();
	G32( self ) = 0;
}
FN( "??1CTextureReference@@QAE@XZ" ) { DropTexture( SELF ); return 0; }
FN( "?Init@CTextureReference@@QAEXPBD0_NH@Z" )
{
	CTextureReference reference;
	reference.Init( S( A( 0 ) ), SN( A( 1 ) ), BOOLARG( 2 ), A( 3 ) );
	if ( reference.IsValid() )
		reference->IncrementReferenceCount();
	DropTexture( SELF );
	G32( SELF ) = PM_Interface( "ITexture", reference );
	return 4;
}

//-----------------------------------------------------------------------------
// Models
//-----------------------------------------------------------------------------
// the library reads the start of both of these itself
static uint32_t CopiedHandle( const void *pObject, uint32_t nSize )
{
	uint32_t va = PM_Handle( pObject, nSize );
	if ( va )
		memcpy( G( va ), pObject, nSize );
	return va;
}
static uint32_t StudioHdrHandle( const studiohdr_t *pStudioHdr )
{
	return CopiedHandle( pStudioHdr, sizeof( studiohdr_t ) );
}
METHOD( IMDLCache, 13, GetStudioHdr ) { c->eax = StudioHdrHandle( g_pMDLCache->GetStudioHdr( (MDLHandle_t)A( 0 ) ) ); return 1; }
METHOD( IMDLCache, 14, GetHardwareData ) { c->eax = CopiedHandle( g_pMDLCache->GetHardwareData( (MDLHandle_t)A( 0 ) ), 8 ); return 1; }
METHOD( IMDLCache, 30, BeginLock ) { g_pMDLCache->BeginLock(); return 0; }
METHOD( IMDLCache, 31, EndLock ) { g_pMDLCache->EndLock(); return 0; }
METHOD( IVModelInfo, 41, FindOrLoadModel ) { c->eax = PM_Handle( modelinfo->FindOrLoadModel( S( A( 0 ) ) ) ); return 1; }
METHOD( IVModelInfo, 42, GetCacheHandle ) { c->eax = modelinfo->GetCacheHandle( PM_Object< model_t >( A( 0 ) ) ); return 1; }

#define STUDIO( slot, name, taken, ... ) \
	METHOD( IStudioRender, slot, name ) { g_pStudioRender->name( __VA_ARGS__ ); return taken; }
STUDIO( 19, SetAmbientLightColors, 1, &VECTOR( 0 ) )
STUDIO( 21, SetLocalLights, 2, A( 0 ), (LightDesc_t *)SN( A( 1 ) ) )
STUDIO( 26, SetColorModulation, 1, (float *)G( A( 0 ) ) )
STUDIO( 27, SetAlphaModulation, 1, FARG( 0 ) )
STUDIO( 39, ClearAllShadows, 0 )
METHOD( IStudioRender, 38, AddShadow )
{
	// studiorender keeps the pointers until ClearAllShadows
	static FlashlightState_t s_states[4];
	static int s_nNext;
	FlashlightState_t *pState = NULL;
	if ( A( 2 ) )
	{
		pState = &s_states[s_nNext++ % ARRAYSIZE( s_states )];
		PM_ReadFlashlight( A( 2 ), *pState );
	}
	g_pStudioRender->AddShadow( MATERIAL( 0 ), NULL, pState, (VMatrix *)SN( A( 3 ) ), TEXTURE( 4 ) );
	return 5;
}

// one of the library's models, as the engine sees it
class CLibraryRenderable : public CDefaultClientRenderable
{
public:
	uint32_t m_va;
	enum { GET_RENDER_ORIGIN = 1, GET_RENDER_ANGLES, SHOULD_DRAW, GET_MODEL = 8, SETUP_BONES = 13, GET_RENDER_BOUNDS = 17, RENDERABLE_TO_WORLD = 32 };
	virtual const Vector &GetRenderOrigin() { return *(Vector *)G( PM_Virtual( m_va, GET_RENDER_ORIGIN ) ); }
	virtual const QAngle &GetRenderAngles() { return *(QAngle *)G( PM_Virtual( m_va, GET_RENDER_ANGLES ) ); }
	virtual const matrix3x4_t &RenderableToWorldTransform() { return *(matrix3x4_t *)G( PM_Virtual( m_va, RENDERABLE_TO_WORLD ) ); }
	virtual bool ShouldDraw() { return ( PM_Virtual( m_va, SHOULD_DRAW ) & 0xFF ) != 0; }
	virtual const model_t *GetModel() const { return PM_Object< model_t >( PM_Virtual( m_va, GET_MODEL ) ); }
	virtual void GetRenderBounds( Vector &mins, Vector &maxs )
	{
		uint32_t bounds = PM_Alloc( 2 * sizeof( Vector ) );
		PM_Virtual( m_va, GET_RENDER_BOUNDS, 2, bounds, bounds + sizeof( Vector ) );
		mins = ( (Vector *)G( bounds ) )[0];
		maxs = ( (Vector *)G( bounds ) )[1];
		PM_Free( bounds );
	}
	virtual bool SetupBones( matrix3x4a_t *pBoneToWorldOut, int nMaxBones, int nBoneMask, float flCurrentTime )
	{
		uint32_t bones = pBoneToWorldOut ? PM_Alloc( nMaxBones * sizeof( matrix3x4a_t ) ) : 0;
		uint32_t time;
		memcpy( &time, &flCurrentTime, sizeof( time ) );
		bool bResult = ( PM_Virtual( m_va, SETUP_BONES, 4, bones, nMaxBones, nBoneMask, time ) & 0xFF ) != 0;
		if ( bones )
			memcpy( pBoneToWorldOut, G( bones ), nMaxBones * sizeof( matrix3x4a_t ) );
		PM_Free( bones );
		return bResult;
	}
};

// the library passes what it gets here straight to DrawModel, so the real structures stay on this side
static DrawModelInfo_t s_drawInfo;
static matrix3x4a_t *s_pBones;
METHOD( IVModelRender, 1, ForcedMaterialOverride ) { modelrender->ForcedMaterialOverride( MATERIAL( 0 ), (OverrideType_t)A( 1 ) ); return 2; }
METHOD( IVModelRender, 11, DrawModelShadowSetup )
{
	static CLibraryRenderable s_renderable;
	s_renderable.m_va = A( 0 );
	memset( &s_drawInfo, 0, sizeof( s_drawInfo ) );
	s_pBones = modelrender->DrawModelShadowSetup( &s_renderable, A( 1 ), A( 2 ), &s_drawInfo, NULL );
	c->eax = s_pBones ? A( 3 ) : 0;
	return 5;
}
METHOD( IStudioRender, 28, DrawModel )
{
	g_pStudioRender->DrawModel( NULL, s_drawInfo, s_pBones, (float *)SN( A( 3 ) ), (float *)SN( A( 4 ) ), VECTOR( 5 ), A( 6 ) );
	return 7;
}
FN( "?DefaultRenderBoundsWorldspace@@YAXPAVIClientRenderable@@AAVVector@@1@Z" )
{
	CLibraryRenderable renderable;
	renderable.m_va = A( 0 );
	DefaultRenderBoundsWorldspace( &renderable, VECTOR( 1 ), VECTOR( 2 ) );
	return 0;
}

// the library reads the first two fields of its CStudioHdr. the real one is in fields that it never reads
struct LibraryStudioHdr
{
	uint32_t studioHdr, virtualModel, unread[20];
	uint32_t real[2], last;
};
static CStudioHdr *&HostStudioHdr( uint32_t va ) { return *(CStudioHdr **)( (LibraryStudioHdr *)G( va ) )->real; }
static void TermStudioHdr( uint32_t va )
{
	delete HostStudioHdr( va );
	memset( G( va ), 0, sizeof( LibraryStudioHdr ) );
}
FN( "??0CStudioHdr@@QAE@XZ" ) { memset( G( SELF ), 0, sizeof( LibraryStudioHdr ) ); c->eax = SELF; return 0; }
FN( "?Term@CStudioHdr@@QAEXXZ" ) { TermStudioHdr( SELF ); return 0; }
FN( "?Init@CStudioHdr@@QAEXPBUstudiohdr_t@@PAVIMDLCache@@@Z" )
{
	TermStudioHdr( SELF );
	CStudioHdr *pStudioHdr = new CStudioHdr;
	pStudioHdr->Init( PM_Object< studiohdr_t >( A( 0 ) ) );
	HostStudioHdr( SELF ) = pStudioHdr;
	LibraryStudioHdr *pCopy = (LibraryStudioHdr *)G( SELF );
	// it also reads the sequences, which follow the header in the model's file
	if ( const studiohdr_t *pFile = pStudioHdr->GetRenderHdr() )
		pCopy->studioHdr = CopiedHandle( pFile, MAX( sizeof( studiohdr_t ), pFile->localseqindex + pFile->numlocalseq * sizeof( mstudioseqdesc_t ) ) );
	pCopy->virtualModel = pStudioHdr->GetVirtualModel() != NULL;
	return 2;
}
FN( "?GetNumSeq_Internal@CStudioHdr@@QBEHXZ" ) { c->eax = HostStudioHdr( SELF )->GetNumSeq(); return 0; }
FN( "?pSeqdesc_Internal@CStudioHdr@@QAEAAUmstudioseqdesc_t@@H@Z" ) { c->eax = CopiedHandle( &HostStudioHdr( SELF )->pSeqdesc( A( 0 ) ), sizeof( mstudioseqdesc_t ) ); return 1; }
FN( "?Studio_CPS@@YAMPBVCStudioHdr@@AAUmstudioseqdesc_t@@HQBM@Z" )
{
	// argument 1 is the library's copy of sequence number A( 2 )
	CStudioHdr *pStudioHdr = HostStudioHdr( A( 0 ) );
	RETURN_FLOAT( Studio_CPS( pStudioHdr, pStudioHdr->pSeqdesc( A( 2 ) ), A( 2 ), (float *)G( A( 3 ) ) ) );
	return 0;
}
FN( "?Studio_BuildMatrices@@YAXPBVCStudioHdr@@ABVQAngle@@ABVVector@@QBV3@QBVQuaternion@@HMQAVmatrix3x4a_t@@H@Z" )
{
	Studio_BuildMatrices( HostStudioHdr( A( 0 ) ), *(QAngle *)G( A( 1 ) ), VECTOR( 2 ), &VECTOR( 3 ), (Quaternion *)G( A( 4 ) ), A( 5 ), FARG( 6 ), (matrix3x4a_t *)G( A( 7 ) ), A( 8 ) );
	return 0;
}
FN( "??0IBoneSetup@@QAE@PBVCStudioHdr@@HQBMPAVIPoseDebugger@@@Z" )
{
	G32( SELF ) = PM_Handle( new IBoneSetup( HostStudioHdr( A( 0 ) ), A( 1 ), (float *)SN( A( 2 ) ) ) );
	c->eax = SELF;
	return 4;
}
FN( "??1IBoneSetup@@QAE@XZ" ) { delete PM_Object< IBoneSetup >( G32( SELF ) ); return 0; }
FN( "?InitPose@IBoneSetup@@QAEXQAVVector@@QAVQuaternionAligned@@@Z" )
{
	PM_Object< IBoneSetup >( G32( SELF ) )->InitPose( &VECTOR( 0 ), (QuaternionAligned *)G( A( 1 ) ) );
	return 2;
}
FN( "?AccumulatePose@IBoneSetup@@QAEXQAVVector@@QAVQuaternion@@HMMMPAVCIKContext@@@Z" )
{
	PM_Object< IBoneSetup >( G32( SELF ) )->AccumulatePose( &VECTOR( 0 ), (Quaternion *)G( A( 1 ) ), A( 2 ), FARG( 3 ), FARG( 4 ), FARG( 5 ), NULL );
	return 7;
}
FN( "?RecalculateDerivedValues@LightDesc_t@@QAEXXZ" ) { ( (LightDesc_t *)G( SELF ) )->RecalculateDerivedValues(); return 0; }

#define INDICES( name ) FN( "?" #name "@@YAXPAGHH@Z" ) { name( (unsigned short *)G( A( 0 ) ), A( 1 ), A( 2 ) ); return 0; }
INDICES( GenerateLineLoopIndexBuffer )
INDICES( GenerateLineStripIndexBuffer )
INDICES( GeneratePolygonIndexBuffer )
INDICES( GenerateQuadIndexBuffer )
INDICES( GenerateSequentialIndexBuffer )

//-----------------------------------------------------------------------------
// Windows, text and the mouse
//-----------------------------------------------------------------------------
METHOD( ISurface, 22, DrawSetTextFont ) { g_pVGuiSurface->DrawSetTextFont( A( 0 ) ); return 1; }
METHOD( ISurface, 24, DrawSetTextColor ) { g_pVGuiSurface->DrawSetTextColor( A( 0 ), A( 1 ), A( 2 ), A( 3 ) ); return 4; }
METHOD( ISurface, 25, DrawSetTextPos ) { g_pVGuiSurface->DrawSetTextPos( A( 0 ), A( 1 ) ); return 2; }
METHOD( ISurface, 42, GetScreenSize ) { g_pVGuiSurface->GetScreenSize( *(int *)G( A( 0 ) ), *(int *)G( A( 1 ) ) ); return 2; }
// a character has 2 bytes in the library
static std::wstring WideText( uint32_t va )
{
	const uint16_t *pText = (const uint16_t *)G( va );
	std::wstring text;
	for ( ; *pText; pText++ )
		text += (wchar_t)*pText;
	return text;
}
METHOD( ISurface, 77, GetTextSize ) { g_pVGuiSurface->GetTextSize( A( 0 ), WideText( A( 1 ) ).c_str(), *(int *)G( A( 2 ) ), *(int *)G( A( 3 ) ) ); return 4; }
METHOD( ISurface, 115, CreateCursorFromFile )
{
	c->eax = (uint32_t)g_pVGuiSurface->CreateCursorFromFile( S( A( 0 ) ), SN( A( 1 ) ) );
	return 2;
}
METHOD( ISurface, 130, DrawUnicodeString ) { g_pVGuiSurface->DrawUnicodeString( WideText( A( 0 ) ).c_str(), (FontDrawType_t)A( 1 ) ); return 2; }
METHOD( ILocalize, 10, Find )
{
	static std::unordered_map< const wchar_t *, uint32_t > s_copies;
	const wchar_t *pText = g_pVGuiLocalize->Find( S( A( 0 ) ) );
	if ( !pText )
		return 1;
	uint32_t &copy = s_copies[pText];
	if ( !copy )
	{
		int nLength = (int)wcslen( pText );
		copy = PM_Alloc( ( nLength + 1 ) * 2 );
		for ( int i = 0; i <= nLength; i++ )
			( (uint16_t *)G( copy ) )[i] = (uint16_t)pText[i];
	}
	c->eax = copy;
	return 1;
}
METHOD( IScheme, 3, GetFont ) { c->eax = (uint32_t)PM_Object< vgui::IScheme >( SELF )->GetFont( S( A( 0 ) ), BOOLARG( 1 ) ); return 2; }
METHOD( IInput, 8, GetCursorPos ) { g_pVGuiInput->GetCursorPos( *(int *)G( A( 0 ) ), *(int *)G( A( 1 ) ) ); return 2; }
METHOD( IInput, 11, IsMouseDown ) { c->eax = g_pVGuiInput->IsMouseDown( (ButtonCode_t)A( 0 ) ); return 1; }
METHOD( IInput, 16, IsKeyDown ) { c->eax = g_pVGuiInput->IsKeyDown( (ButtonCode_t)A( 0 ) ); return 1; }
METHOD( Frame, 35, SetCursor ) { PM_Object< CPuzzleMakerFrame >( SELF )->SetCursor( A( 0 ) ); return 1; }
METHOD( Frame, 251, PrecacheSound ) { PM_Object< CPuzzleMakerFrame >( SELF )->PrecacheSound( S( A( 0 ) ) ); return 1; }
METHOD( Frame, 252, PlaySoundEffect ) { c->eax = PM_Object< CPuzzleMakerFrame >( SELF )->PlaySoundEffect( S( A( 0 ) ) ); return 1; }
METHOD( Frame, 253, StopSoundByGUID ) { PM_Object< CPuzzleMakerFrame >( SELF )->StopSoundByGUID( A( 0 ) ); return 1; }

//-----------------------------------------------------------------------------
// The game, and the map tools
//-----------------------------------------------------------------------------
METHOD( IVEngineClient, 20, GetMaxClients ) { c->eax = engine->GetMaxClients(); return 0; }
METHOD( IVEngineClient, 25, IsInGame ) { c->eax = engine->IsInGame(); return 0; }
METHOD( IVEngineClient, 104, ExecuteClientCmd ) { engine->ExecuteClientCmd( S( A( 0 ) ) ); return 1; }
METHOD( IVEngineClient, 108, ClientCmd_Unrestricted ) { engine->ClientCmd_Unrestricted( S( A( 0 ) ) ); return 1; }
METHOD( IVEngineClient, 124, GetSaveDirName )
{
	static uint32_t s_name;
	c->eax = s_name = PM_String( s_name, engine->GetSaveDirName() );
	return 0;
}
METHOD( IGameEventManager2, 6, CreateEvent ) { c->eax = PM_Handle( gameeventmanager->CreateEvent( S( A( 0 ) ), BOOLARG( 1 ), (int *)SN( A( 2 ) ) ) ); return 3; }
METHOD( IGameEventManager2, 8, FireEventClientSide ) { c->eax = gameeventmanager->FireEventClientSide( PM_Object< IGameEvent >( A( 0 ) ) ); return 1; }
METHOD( IProcessUtils, 9, StartProcess )
{
	CUtlString command = S( A( 0 ) );
#ifndef _WIN32
	// the library names Windows programs, such as bin/vbsp.exe
	if ( char *pExtension = V_strstr( command.Get(), ".exe" ) )
		memmove( pExtension, pExtension + 4, V_strlen( pExtension + 4 ) + 1 );
#endif
	c->eax = PM_Interface( "IProcess", g_pProcessUtils->StartProcess( command.Get(), A( 1 ), SN( A( 2 ) ) ) );
	return 3;
}
METHOD( IProcess, 0, Release ) { PM_Object< IProcess >( SELF )->Release(); return 0; }
METHOD( IProcess, 1, Abort ) { PM_Object< IProcess >( SELF )->Abort(); return 0; }
METHOD( IProcess, 2, IsComplete ) { c->eax = PM_Object< IProcess >( SELF )->IsComplete(); return 0; }
METHOD( IProcess, 5, GetStdout ) { c->eax = PM_Interface( "IPipeRead", PM_Object< IProcess >( SELF )->GetStdout() ); return 0; }
METHOD( IProcess, 6, GetStderr ) { c->eax = PM_Interface( "IPipeRead", PM_Object< IProcess >( SELF )->GetStderr() ); return 0; }
METHOD( IProcess, 7, GetExitCode ) { c->eax = PM_Object< IProcess >( SELF )->GetExitCode(); return 0; }
METHOD( IPipeRead, 2, ReadAvailable )
{
	CUtlString text;
	PM_Object< IPipeRead >( SELF )->ReadAvailable( text, (int)A( 1 ) );
	PM_SetString( A( 0 ), text.Get() );
	return 2;
}

//-----------------------------------------------------------------------------
// Files. IBaseFileSystem is in tier1.cpp, beside the buffers it fills
//-----------------------------------------------------------------------------
METHOD( IFileSystem, 15, RelativePathToFullPath )
{
	PathTypeQuery_t type = PATH_IS_NORMAL;
	c->eax = g_pFullFileSystem->RelativePathToFullPath( S( A( 0 ) ), SN( A( 1 ) ), S( A( 2 ) ), A( 3 ), (PathTypeFilter_t)A( 4 ), &type ) ? A( 2 ) : 0;
	if ( A( 5 ) )
		G32( A( 5 ) ) = type;
	return 6;
}
METHOD( IFileSystem, 18, RemoveFile ) { g_pFullFileSystem->RemoveFile( S( A( 0 ) ), SN( A( 1 ) ) ); return 2; }
METHOD( IFileSystem, 20, CreateDirHierarchy ) { g_pFullFileSystem->CreateDirHierarchy( S( A( 0 ) ), SN( A( 1 ) ) ); return 2; }
static uint32_t FoundFile( const char *pName )
{
	static uint32_t s_name;
	return pName ? s_name = PM_String( s_name, pName ) : 0;
}
METHOD( IFileSystem, 30, FindFirst ) { c->eax = FoundFile( g_pFullFileSystem->FindFirst( S( A( 0 ) ), (FileFindHandle_t *)G( A( 1 ) ) ) ); return 2; }
METHOD( IFileSystem, 31, FindNext ) { c->eax = FoundFile( g_pFullFileSystem->FindNext( A( 0 ) ) ); return 1; }

//-----------------------------------------------------------------------------
// Pictures. Valve's JPEG writer keeps libjpeg's 32-bit structures on its stack, so this one replaces it
//-----------------------------------------------------------------------------
FN( "?ImgUtl_StretchRGBAImage@@YA?AW4ConversionErrorType@@PBEHHPAEHH@Z" )
{
	c->eax = ImgUtl_StretchRGBAImage( G( A( 0 ) ), A( 1 ), A( 2 ), G( A( 3 ) ), A( 4 ), A( 5 ) );
	return 0;
}

struct JpegWriter
{
	jpeg_destination_mgr manager;
	CUtlBuffer *pOut;
	JOCTET block[4096];
};
static void JpegInit( j_compress_ptr pInfo )
{
	JpegWriter *pWriter = (JpegWriter *)pInfo->dest;
	pWriter->manager.next_output_byte = pWriter->block;
	pWriter->manager.free_in_buffer = sizeof( pWriter->block );
}
static boolean JpegFlush( j_compress_ptr pInfo )
{
	JpegWriter *pWriter = (JpegWriter *)pInfo->dest;
	pWriter->pOut->Put( pWriter->block, sizeof( pWriter->block ) );
	JpegInit( pInfo );
	return TRUE;
}
static void JpegFinish( j_compress_ptr pInfo )
{
	JpegWriter *pWriter = (JpegWriter *)pInfo->dest;
	pWriter->pOut->Put( pWriter->block, sizeof( pWriter->block ) - (int)pWriter->manager.free_in_buffer );
}
struct JpegError
{
	jpeg_error_mgr manager;
	jmp_buf jump;
};
static void JpegFail( j_common_ptr pInfo ) { longjmp( ( (JpegError *)pInfo->err )->jump, 1 ); }

// returns true if it fails, as Valve's does
static bool WriteJpeg( const unsigned char *pPixels, int nWidth, int nHeight, const char *pFileName )
{
	CUtlBuffer out;
	CUtlMemory< unsigned char > row( 0, nWidth * 3 );
	jpeg_compress_struct info;
	JpegError error;
	JpegWriter writer;
	info.err = jpeg_std_error( &error.manager );
	error.manager.error_exit = JpegFail;
	if ( setjmp( error.jump ) )
	{
		jpeg_destroy_compress( &info );
		return true;
	}
	jpeg_create_compress( &info );
	writer.manager.init_destination = JpegInit;
	writer.manager.empty_output_buffer = JpegFlush;
	writer.manager.term_destination = JpegFinish;
	writer.pOut = &out;
	info.dest = &writer.manager;
	info.image_width = nWidth;
	info.image_height = nHeight;
	info.input_components = 3;
	info.in_color_space = JCS_RGB;
	jpeg_set_defaults( &info );
	jpeg_set_quality( &info, 100, TRUE );
	jpeg_start_compress( &info, TRUE );
	while ( info.next_scanline < info.image_height )
	{
		for ( int i = 0; i < nWidth; i++, pPixels += 4 )
			memcpy( &row[i * 3], pPixels, 3 );
		JSAMPROW pRow = row.Base();
		jpeg_write_scanlines( &info, &pRow, 1 );
	}
	jpeg_finish_compress( &info );
	jpeg_destroy_compress( &info );
	if ( FileHandle_t hFile = g_pFullFileSystem->Open( pFileName, "wb", "LOCAL" ) )
	{
		g_pFullFileSystem->Write( out.Base(), out.TellPut(), hFile );
		g_pFullFileSystem->Close( hFile );
	}
	return false;
}
FN( "?ImgUtl_WriteRGBAToJPEG@@YA_NPAEIIPBD@Z" ) { c->eax = WriteJpeg( G( A( 0 ) ), A( 1 ), A( 2 ), S( A( 3 ) ) ); return 0; }
