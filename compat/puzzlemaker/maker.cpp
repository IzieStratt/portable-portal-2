// the game's side of IPuzzleMaker: starts the translated library and passes the game's calls to it
#include <map>
#include <unordered_map>
#include <vector>
#include "marshal.h"
#include "tier3/tier3.h"
#include "globalvars_base.h"
struct pm_symbol
{
	uint32_t va;
	const char *name;
};
#include "symbols.h"
#include "tier0/memdbgon.h"

extern "C" const uint32_t pm_image[];
extern IVEngineClient *engine;
extern IVModelInfoClient *modelinfo;
extern IVModelRender *modelrender;
extern IGameEventManager2 *gameeventmanager;
extern CGlobalVarsBase *gpGlobals;

//-----------------------------------------------------------------------------
// The library's heap: power-of-two blocks. The word before a block has its size
//-----------------------------------------------------------------------------
static uint32_t s_nHeapTop = PM_HEAP, s_nCommitted = PM_HEAP, s_free[32];

uint32_t PM_Alloc( uint32_t nSize )
{
	int nBits = 4;
	while ( ( 1u << nBits ) < nSize )
		nBits++;
	uint32_t va = s_free[nBits];
	if ( va )
	{
		s_free[nBits] = G32( va );
		return va;
	}
	uint32_t nEnd = s_nHeapTop + 16 + ( 1u << nBits );
	if ( nEnd > PM_HEAP_END || nEnd < s_nHeapTop )
		Error( "The Puzzle Maker is out of memory\n" );
	while ( nEnd > s_nCommitted )
	{
		pm_commit( s_nCommitted, 1 << 20 );
		s_nCommitted += 1 << 20;
	}
	va = s_nHeapTop + 16;
	s_nHeapTop = nEnd;
	G32( va - 4 ) = nBits;
	return va;
}

void PM_Free( uint32_t va )
{
	if ( !va )
		return;
	int nBits = G32( va - 4 );
	G32( va ) = s_free[nBits];
	s_free[nBits] = va;
}

uint32_t PM_Realloc( uint32_t va, uint32_t nSize )
{
	if ( !va )
		return PM_Alloc( nSize );
	uint32_t nOldSize = 1u << G32( va - 4 );
	if ( nSize <= nOldSize )
		return va;
	uint32_t moved = PM_Alloc( nSize );
	memcpy( G( moved ), G( va ), nOldSize );
	PM_Free( va );
	return moved;
}

uint32_t PM_String( uint32_t old, const char *pText )
{
	if ( old && !strcmp( S( old ), pText ) )
		return old;
	PM_Free( old );
	uint32_t va = PM_Alloc( (uint32_t)strlen( pText ) + 1 );
	strcpy( S( va ), pText );
	return va;
}

FN( "IMemAlloc#1" ) { c->eax = PM_Alloc( A( 0 ) ); return 1; }
FN( "IMemAlloc#3" ) { c->eax = PM_Realloc( A( 0 ), A( 1 ) ); return 2; }
FN( "IMemAlloc#5" ) { PM_Free( A( 0 ) ); return 1; }

//-----------------------------------------------------------------------------
// Functions outside the library
//-----------------------------------------------------------------------------
static Adapter *s_pAdapters;
Adapter::Adapter( const char *pName, int ( *pCall )( pm_call * ), int nFloatsIn ) : name( pName ), next( s_pAdapters )
{
	outside.call = pCall;
	outside.floats_in = nFloatsIn;
	s_pAdapters = this;
}

struct Outside
{
	std::string name;
	const Adapter *pAdapter;
};
static std::unordered_map< uint32_t, Outside > s_imports;
static std::vector< Outside > s_outside;

static const Adapter *FindAdapter( const std::string &name )
{
	static std::unordered_map< std::string, const Adapter * > s_byName;
	if ( s_byName.empty() )
	{
		for ( const Adapter *p = s_pAdapters; p; p = p->next )
			s_byName[p->name] = p;
	}
	std::unordered_map< std::string, const Adapter * >::iterator i = s_byName.find( name );
	return i == s_byName.end() ? NULL : i->second;
}

static const char *LibraryFunction( uint32_t va )
{
	const char *pName = "?";
	for ( int i = 0; i < ARRAYSIZE( pm_function_names ) && pm_function_names[i].va <= va; i++ )
		pName = pm_function_names[i].name;
	return pName;
}

const pm_outside *pm_find_outside( uint32_t va )
{
	const Outside *pOutside = NULL;
	if ( va >= PM_OUTSIDE )
	{
		uint32_t nIndex = ( va - PM_OUTSIDE ) / 16;
		if ( nIndex < s_outside.size() )
			pOutside = &s_outside[nIndex];
	}
	else
	{
		std::unordered_map< uint32_t, Outside >::iterator i = s_imports.find( va );
		if ( i != s_imports.end() )
			pOutside = &i->second;
	}
	if ( !pOutside || !pOutside->pAdapter )
		Error( "The Puzzle Maker cannot call %s (%x), from %s\n", pOutside ? pOutside->name.c_str() : "nothing", va, LibraryFunction( G32( pm_stack_pointer() ) ) );
	return &pOutside->pAdapter->outside;
}

uint32_t PM_Outside( const char *pName )
{
	Outside outside = { pName, FindAdapter( pName ) };
	s_outside.push_back( outside );
	return PM_OUTSIDE + 16 * (uint32_t)( s_outside.size() - 1 );
}

static uint32_t InterfaceTable( const std::string &name )
{
	static std::unordered_map< std::string, uint32_t > s_tables;
	uint32_t &table = s_tables[name];
	if ( !table )
	{
		table = PM_Alloc( 256 * 4 );
		for ( int i = 0; i < 256; i++ )
			G32( table + 4 * i ) = PM_Outside( ( name + "#" + std::to_string( i ) ).c_str() );
	}
	return table;
}

static uint32_t NewHandle( const void *pObject, uint32_t nSize )
{
	uint32_t va = PM_Alloc( nSize + 16 ) + 16;
	memcpy( G( va - 8 ), &pObject, sizeof( pObject ) );
	memset( G( va ), 0, nSize );
	return va;
}

uint32_t PM_Handle( const void *pObject, uint32_t nSize )
{
	static std::map< std::pair< const void *, uint32_t >, uint32_t > s_handles;
	if ( !pObject )
		return 0;
	uint32_t &va = s_handles[std::make_pair( pObject, nSize )];
	if ( !va )
		va = NewHandle( pObject, nSize );
	return va;
}

typedef std::pair< const void *, const char * > InterfaceKey;
struct InterfaceLess
{
	bool operator()( const InterfaceKey &a, const InterfaceKey &b ) const
	{
		return a.first != b.first ? a.first < b.first : strcmp( a.second, b.second ) < 0;
	}
};

uint32_t PM_Interface( const char *pName, const void *pObject )
{
	static std::map< InterfaceKey, uint32_t, InterfaceLess > s_interfaces;
	if ( !pObject )
		return 0;
	uint32_t &va = s_interfaces[std::make_pair( pObject, pName )];
	if ( !va )
	{
		va = NewHandle( pObject, 32 );
		G32( va ) = InterfaceTable( pName );
	}
	return va;
}

//-----------------------------------------------------------------------------
// Structures with pointers in them
//-----------------------------------------------------------------------------
// the parts of FlashlightState_t before and after its two pointers are the same on both sides
enum { FLASHLIGHT_SIZE = 252, FLASHLIGHT_TEXTURE = 100, FLASHLIGHT_MATERIAL = 104, FLASHLIGHT_REST = 108 };
#define POINTER_AFTER( nSize ) ( ( ( nSize ) + sizeof( void * ) - 1 ) & ~( sizeof( void * ) - 1 ) )
COMPILE_TIME_ASSERT( offsetof( FlashlightState_t, m_pSpotlightTexture ) == POINTER_AFTER( FLASHLIGHT_TEXTURE ) );
COMPILE_TIME_ASSERT( sizeof( FlashlightState_t ) - offsetof( FlashlightState_t, m_nSpotlightTextureFrame ) == FLASHLIGHT_SIZE - FLASHLIGHT_REST );

void PM_ReadFlashlight( uint32_t va, FlashlightState_t &state )
{
	memcpy( (void *)&state, G( va ), FLASHLIGHT_TEXTURE );
	state.m_pSpotlightTexture = PM_Object< ITexture >( G32( va + FLASHLIGHT_TEXTURE ) );
	state.m_pProjectedMaterial = PM_Object< IMaterial >( G32( va + FLASHLIGHT_MATERIAL ) );
	memcpy( &state.m_nSpotlightTextureFrame, G( va + FLASHLIGHT_REST ), FLASHLIGHT_SIZE - FLASHLIGHT_REST );
}

void PM_WriteFlashlight( uint32_t va, const FlashlightState_t &state )
{
	memcpy( G( va ), (const void *)&state, FLASHLIGHT_TEXTURE );
	G32( va + FLASHLIGHT_TEXTURE ) = PM_Interface( "ITexture", state.m_pSpotlightTexture );
	G32( va + FLASHLIGHT_MATERIAL ) = PM_Interface( "IMaterial", state.m_pProjectedMaterial );
	memcpy( G( va + FLASHLIGHT_REST ), &state.m_nSpotlightTextureFrame, FLASHLIGHT_SIZE - FLASHLIGHT_REST );
}

struct LibraryPuzzleInfo
{
	uint32_t strings[6][4];
	uint64 numbers[3];
	uint8 coop, unused[7];
};
static CUtlString PuzzleFilesInfo_t::*const s_puzzleStrings[] = { &PuzzleFilesInfo_t::m_strPuzzleTitle, &PuzzleFilesInfo_t::m_strDescription, &PuzzleFilesInfo_t::m_strPuzzleFileName,
	&PuzzleFilesInfo_t::m_strMapFileName, &PuzzleFilesInfo_t::m_strScreenshotFileName, &PuzzleFilesInfo_t::m_strSteamIDPath };

// memory in the library for the length of a call
class CTemporary
{
public:
	explicit CTemporary( uint32_t nSize ) : m_va( PM_Alloc( nSize ) ) { memset( G( m_va ), 0, nSize ); }
	explicit CTemporary( const char *pText ) : m_va( pText ? PM_String( 0, pText ) : 0 ) {}
	~CTemporary() { PM_Free( m_va ); }
	operator uint32_t() const { return m_va; }

private:
	uint32_t m_va;
};

//-----------------------------------------------------------------------------
// Calls into the library
//-----------------------------------------------------------------------------
static uint32_t Global( const char *pName )
{
	for ( int i = 0; i < ARRAYSIZE( pm_global_names ); i++ )
	{
		if ( !strcmp( pm_global_names[i].name, pName ) )
			return pm_global_names[i].va;
	}
	Error( "The Puzzle Maker has no %s\n", pName );
	return 0;
}

struct LibraryGlobals
{
	uint32_t numbers[11], saveData;
	bool client, remoteClient;
	int32_t networkingBase, randomizeWindow;
};
static uint32_t s_globals;
static int s_nDepth;

static void BeforeCall()
{
	if ( s_nDepth++ || !s_globals )
		return;
	LibraryGlobals *pGlobals = (LibraryGlobals *)G( s_globals );
	COMPILE_TIME_ASSERT( offsetof( CGlobalVarsBase, pSaveData ) == POINTER_AFTER( sizeof( pGlobals->numbers ) ) );
	memcpy( pGlobals->numbers, gpGlobals, sizeof( pGlobals->numbers ) );
	PM_UpdateSettings();
}

uint32_t PM_Call( uint32_t va, uint32_t self, int nArgs, uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3 )
{
	uint32_t args[] = { a0, a1, a2, a3 };
	BeforeCall();
	uint32_t result = pm_enter( va, self, false, nArgs, args ).eax;
	s_nDepth--;
	return result;
}

uint32_t PM_Virtual( uint32_t self, int nSlot, int nArgs, uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3 )
{
	return PM_Call( G32( G32( self ) + 4 * nSlot ), self, nArgs, a0, a1, a2, a3 );
}

float PM_VirtualFloat( uint32_t self, int nSlot, int nArgs, uint32_t a0, uint32_t a1, uint32_t a2 )
{
	uint32_t args[] = { a0, a1, a2 };
	BeforeCall();
	float result = (float)pm_enter( G32( G32( self ) + 4 * nSlot ), self, true, nArgs, args ).st0;
	s_nDepth--;
	return result;
}

// the timer that the library reads itself. it counts nanoseconds here
extern "C" uint64_t xbox_ReadTimeStampCounter( void ) { return (uint64_t)( Plat_FloatTime() * 1e9 ); }

static uint32_t StartLibrary()
{
	pm_memory_init();
	pm_commit( PM_BASE, AlignValue( PM_IMAGE_SIZE, 1 << 16 ) );
	memcpy( G( PM_BASE ), pm_image, PM_IMAGE_DATA );
	for ( int i = 0; i < ARRAYSIZE( pm_import_names ); i++ )
	{
		Outside outside = { pm_import_names[i].name, FindAdapter( pm_import_names[i].name ) };
		s_imports[pm_import_names[i].va] = outside;
	}

	const struct
	{
		const char *global, *name;
		const void *pObject;
	} interfaces[] = {
		{ "?engine@@3PAVIVEngineClient@@A", "IVEngineClient", engine },
		{ "?g_pFullFileSystem@@3PAVIFileSystem@@A", "IFileSystem", g_pFullFileSystem },
		{ "?g_pMDLCache@@3PAVIMDLCache@@A", "IMDLCache", g_pMDLCache },
		{ "?g_pProcessUtils@@3PAVIProcessUtils@@A", "IProcessUtils", g_pProcessUtils },
		{ "?g_pStudioRender@@3PAVIStudioRender@@A", "IStudioRender", g_pStudioRender },
		{ "?g_pVGuiInput@@3PAVIInput@vgui@@A", "IInput", g_pVGuiInput },
		{ "?g_pVGuiLocalize@@3PAVIVGUILocalize@vgui@@A", "ILocalize", g_pVGuiLocalize },
		{ "?g_pVGuiSurface@@3PAVISurface@vgui@@A", "ISurface", g_pVGuiSurface },
		{ "?gameeventmanager@@3PAVIGameEventManager2@@A", "IGameEventManager2", gameeventmanager },
		{ "?materials@@3PAVIMaterialSystem@@A", "IMaterialSystem", materials },
		{ "?modelinfo@@3PAVIVModelInfoClient@@A", "IVModelInfo", modelinfo },
		{ "?modelrender@@3PAVIVModelRender@@A", "IVModelRender", modelrender },
	};
	for ( int i = 0; i < ARRAYSIZE( interfaces ); i++ )
		G32( Global( interfaces[i].global ) ) = PM_Interface( interfaces[i].name, interfaces[i].pObject );
	G32( PM_Interface( "IFileSystem", g_pFullFileSystem ) + 4 ) = InterfaceTable( "IBaseFileSystem" );

	s_globals = G32( Global( "?gpGlobals@@3PAVCGlobalVarsBase@@A" ) ) = PM_Alloc( sizeof( LibraryGlobals ) );
	memset( G( s_globals ), 0, sizeof( LibraryGlobals ) );
	( (LibraryGlobals *)G( s_globals ) )->client = true;
	uint32_t allocator = G32( Global( "__imp__g_pMemAlloc" ) ) = PM_Alloc( 4 );
	G32( allocator ) = PM_Interface( "IMemAlloc", g_pMemAlloc );
	const double flMillisecondsPerTick = 1e-6;
	memcpy( G( G32( Global( "__imp__g_ClockSpeedMillisecondsMultiplier" ) ) = PM_Alloc( 8 ) ), &flMillisecondsPerTick, 8 );

	for ( uint32_t va = PM_CONSTRUCTORS; va < PM_CONSTRUCTORS_END; va += 4 )
	{
		if ( G32( va ) )
			PM_Call( G32( va ), 0 );
	}
	return G32( PM_PUZZLE_MAKER );
}

static ScreenshotCallback_t s_pfnScreenshot;
FN( "ScreenshotCallback" ) { s_pfnScreenshot( SN( A( 0 ) ) ); return 0; }

class CTranslatedPuzzleMaker : public IPuzzleMaker
{
	// in the order of IPuzzleMaker
	enum
	{
		CONNECT, APPLY_SCHEME_SETTINGS, SHOW, IS_VISIBLE, FRAME_UPDATE, RENDER, RENDER_GLOW, RENDER_UI, SHOULD_RENDER_WORLD, UPDATE_SNAPSHOT, GET_DEPTH_SHADOW_STATE,
		KEY_CODE_TYPED, KEY_CODE_RELEASED, MOUSE_PRESSED, MOUSE_RELEASED, MOUSE_DOUBLE_PRESSED, MOUSE_WHEELED, CURSOR_MOVED,
		NEW_PUZZLE, LOAD_PUZZLE, SAVE_PUZZLE, COMPILE_PUZZLE, CANCEL_COMPILE, IS_COMPILING, SET_ACTIVE, GET_ACTIVE, HAS_UNSAVED_CHANGES, HAS_UNCOMPILED_CHANGES,
		HAS_ERRORS, IS_OVER_LIMITS, IS_SAVING, TAKE_SCREENSHOT_ASYNC, GET_PUZZLE_INFO, SET_PUZZLE_INFO, CAN_SHOW_IN_GAME_MENU, RESTART_SOUNDS, STOP_SOUNDS,
		GET_CURRENT_COMPILE_PROGRESS, GET_TAGS_FOR_CURRENT_PUZZLE, REQUEST_QUIT_GAME, CAN_QUIT_GAME, QUIT_GAME,
		POST_INIT, LEVEL_INIT_PRE_ENTITY, LEVEL_INIT_POST_ENTITY, LEVEL_SHUTDOWN_POST_ENTITY, SHUTDOWN,
		LOAD_PUZZLE_DEV, SAVE_PUZZLE_DEV, EXPORT_PUZZLE_DEV, PUBLISH_PUZZLE_DEV, AUTO_SAVE_DEV, UPDATE_SAVE_FILE_VERSION, IS_IN_COOP_SESSION
	};
	// retail runs the library's constructors with the client's, but here they need the engine's interfaces
	static uint32_t Self()
	{
		if ( s_self )
			return s_self;
		bool bLate = IsAsleep();
		s_self = StartLibrary();
		if ( bLate )
		{
			if ( s_pFrame )
				PM_Virtual( s_self, POST_INIT, 1, PM_Interface( "Frame", s_pFrame ) );
			if ( s_pScheme )
				PM_Virtual( s_self, APPLY_SCHEME_SETTINGS, 1, PM_Interface( "IScheme", s_pScheme ) );
			if ( s_bInLevel )
			{
				PM_Virtual( s_self, LEVEL_INIT_PRE_ENTITY );
				PM_Virtual( s_self, LEVEL_INIT_POST_ENTITY );
			}
		}
		return s_self;
	}
	// browsers download what the library loads in every level, so there it starts with the first call that an idle one can't answer
	static bool IsAsleep()
	{
#ifdef __EMSCRIPTEN__
		return !s_self;
#else
		return false;
#endif
	}
	static void Do( int nSlot ) { PM_Virtual( Self(), nSlot ); }
	static void Do( int nSlot, int a0 ) { PM_Virtual( Self(), nSlot, 1, a0 ); }
	static void Do( int nSlot, int a0, int a1 ) { PM_Virtual( Self(), nSlot, 2, a0, a1 ); }
	static void Do( int nSlot, const char *pText )
	{
		uint32_t self = Self();
		PM_Virtual( self, nSlot, 1, CTemporary( pText ) );
	}
	static bool Ask( int nSlot ) { return ( PM_Virtual( Self(), nSlot ) & 0xFF ) != 0; }
	static bool Ask( int nSlot, bool bAsleep ) { return IsAsleep() ? bAsleep : Ask( nSlot ); }

	static uint32_t s_self;
	static CPuzzleMakerFrame *s_pFrame;
	static vgui::IScheme *s_pScheme;
	static bool s_bInLevel;

public:
	virtual void Connect( IFileSystem *, IVEngineClient *, IMaterialSystem *, CGlobalVarsBase *, IMDLCache *, IVModelInfoClient *, IVModelRender *, IStudioRender *,
		vgui::ISurface *, vgui::IInput *, vgui::IVGUILocalize *, IProcessUtils *, ICvar *, IGameEventManager2 * ) {}
	virtual void ApplySchemeSettings( vgui::IScheme *pScheme )
	{
		s_pScheme = pScheme;
		if ( !IsAsleep() )
			Do( APPLY_SCHEME_SETTINGS, PM_Interface( "IScheme", pScheme ) );
	}
	virtual void Show( bool bShow ) { Do( SHOW, bShow ); }
	virtual bool IsVisible() { return Ask( IS_VISIBLE, false ); }
	virtual bool FrameUpdate( bool bIgnore ) { return !IsAsleep() && ( PM_Virtual( Self(), FRAME_UPDATE, 1, bIgnore ) & 0xFF ) != 0; }
	virtual void RenderPuzzleMaker( FlashlightState_t *pFlashlight, CTextureReference *pDepthTexture, CTextureReference *pColorTexture, VMatrix *pWorldToShadow )
	{
		uint32_t self = Self();
		CTemporary flashlight( FLASHLIGHT_SIZE ), textures( 8 ), matrix( sizeof( VMatrix ) );
		if ( pFlashlight )
			PM_WriteFlashlight( flashlight, *pFlashlight );
		if ( pDepthTexture )
			G32( textures ) = PM_Interface( "ITexture", *pDepthTexture );
		if ( pColorTexture )
			G32( textures + 4 ) = PM_Interface( "ITexture", *pColorTexture );
		if ( pWorldToShadow )
			memcpy( G( matrix ), pWorldToShadow, sizeof( VMatrix ) );
		PM_Virtual( self, RENDER, 4, pFlashlight ? flashlight : 0, pDepthTexture ? textures : 0, pColorTexture ? textures + 4 : 0, pWorldToShadow ? matrix : 0 );
	}
	virtual void RenderPuzzleMakerGlow() { Do( RENDER_GLOW ); }
	virtual void RenderPuzzleMakerUI( int xOrigin, int yOrigin ) { Do( RENDER_UI, xOrigin, yOrigin ); }
	virtual bool ShouldRenderWorld() { return Ask( SHOULD_RENDER_WORLD, true ); }
	virtual void UpdateSnapshot( ITexture *pTexture )
	{
		if ( !IsAsleep() )
			Do( UPDATE_SNAPSHOT, PM_Interface( "ITexture", pTexture ) );
	}
	virtual bool GetDepthShadowState( FlashlightState_t &flashlightState )
	{
		uint32_t self = Self();
		CTemporary flashlight( FLASHLIGHT_SIZE );
		PM_WriteFlashlight( flashlight, flashlightState );
		bool bResult = ( PM_Virtual( self, GET_DEPTH_SHADOW_STATE, 1, flashlight ) & 0xFF ) != 0;
		PM_ReadFlashlight( flashlight, flashlightState );
		return bResult;
	}
	virtual void OnKeyCodeTyped( ButtonCode_t code ) { Do( KEY_CODE_TYPED, code ); }
	virtual void OnKeyCodeReleased( ButtonCode_t code ) { Do( KEY_CODE_RELEASED, code ); }
	virtual void OnMousePressed( ButtonCode_t code ) { Do( MOUSE_PRESSED, code ); }
	virtual void OnMouseReleased( ButtonCode_t code ) { Do( MOUSE_RELEASED, code ); }
	virtual void OnMouseDoublePressed( ButtonCode_t code ) { Do( MOUSE_DOUBLE_PRESSED, code ); }
	virtual void OnMouseWheeled( int delta ) { Do( MOUSE_WHEELED, delta ); }
	virtual void OnCursorMoved( int x, int y ) { Do( CURSOR_MOVED, x, y ); }
	virtual void NewPuzzle( bool bFromGameMenu ) { Do( NEW_PUZZLE, bFromGameMenu ); }
	virtual void LoadPuzzle( const char *name ) { Do( LOAD_PUZZLE, name ); }
	virtual void SavePuzzle( bool bGenerateFileName ) { Do( SAVE_PUZZLE, bGenerateFileName ); }
	virtual void CompilePuzzle() { Do( COMPILE_PUZZLE ); }
	virtual void CancelCompile() { Do( CANCEL_COMPILE ); }
	virtual bool IsCompiling() { return Ask( IS_COMPILING, false ); }
	virtual void SetActive( bool bActive ) { Do( SET_ACTIVE, bActive ); }
	virtual bool GetActive() const { return Ask( GET_ACTIVE, false ); }
	virtual bool HasUnsavedChanges() { return Ask( HAS_UNSAVED_CHANGES ); }
	virtual bool HasUncompiledChanges() { return Ask( HAS_UNCOMPILED_CHANGES, false ); }
	virtual bool HasErrors() { return Ask( HAS_ERRORS ); }
	virtual bool IsOverLimits() { return Ask( IS_OVER_LIMITS ); }
	virtual bool IsSaving() { return Ask( IS_SAVING, false ); }
	virtual void TakeScreenshotAsync( ScreenshotCallback_t pCallback, bool bUsePuzzleName, bool bAutoSave )
	{
		uint32_t self = Self();
		static uint32_t s_callback = PM_Outside( "ScreenshotCallback" );
		s_pfnScreenshot = pCallback;
		PM_Virtual( self, TAKE_SCREENSHOT_ASYNC, 3, pCallback ? s_callback : 0, bUsePuzzleName, bAutoSave );
	}
	virtual const PuzzleFilesInfo_t &GetPuzzleInfo() const
	{
		static PuzzleFilesInfo_t s_info;
		uint32_t va = PM_Virtual( Self(), GET_PUZZLE_INFO );
		const LibraryPuzzleInfo *pInfo = (LibraryPuzzleInfo *)G( va );
		for ( int i = 0; i < ARRAYSIZE( s_puzzleStrings ); i++ )
			s_info.*s_puzzleStrings[i] = PM_GetString( va + 16 * i );
		s_info.m_uTimeStamp_Created = pInfo->numbers[0];
		s_info.m_uTimeStamp_Modified = pInfo->numbers[1];
		s_info.m_uFileID = pInfo->numbers[2];
		s_info.m_bIsCoop = pInfo->coop != 0;
		return s_info;
	}
	virtual void SetPuzzleInfo( const PuzzleFilesInfo_t &info )
	{
		uint32_t self = Self();
		CTemporary copy( sizeof( LibraryPuzzleInfo ) );
		LibraryPuzzleInfo *pCopy = (LibraryPuzzleInfo *)G( copy );
		for ( int i = 0; i < ARRAYSIZE( s_puzzleStrings ); i++ )
			PM_SetString( copy + 16 * i, ( info.*s_puzzleStrings[i] ).Get() );
		pCopy->numbers[0] = info.m_uTimeStamp_Created;
		pCopy->numbers[1] = info.m_uTimeStamp_Modified;
		pCopy->numbers[2] = info.m_uFileID;
		pCopy->coop = info.m_bIsCoop;
		PM_Virtual( self, SET_PUZZLE_INFO, 1, copy );
		for ( int i = 0; i < ARRAYSIZE( s_puzzleStrings ); i++ )
			PM_Free( pCopy->strings[i][0] );
	}
	virtual bool CanShowInGameMenu() { return Ask( CAN_SHOW_IN_GAME_MENU, true ); }
	virtual void RestartSounds() { if ( !IsAsleep() ) Do( RESTART_SOUNDS ); }
	virtual void StopSounds() { if ( !IsAsleep() ) Do( STOP_SOUNDS ); }
	virtual float GetCurrentCompileProgress( int *pnFailedErrorCode, CUtlString *pstrFailedProcess, PuzzleCompileSteps *peCompileStep )
	{
		uint32_t self = Self();
		CTemporary out( 24 );
		if ( pnFailedErrorCode )
			G32( out ) = *pnFailedErrorCode;
		if ( peCompileStep )
			G32( out + 4 ) = *peCompileStep;
		if ( pstrFailedProcess )
			PM_SetString( out + 8, pstrFailedProcess->Get() );
		float flProgress = PM_VirtualFloat( self, GET_CURRENT_COMPILE_PROGRESS, 3, pnFailedErrorCode ? out : 0, pstrFailedProcess ? out + 8 : 0, peCompileStep ? out + 4 : 0 );
		if ( pnFailedErrorCode )
			*pnFailedErrorCode = G32( out );
		if ( peCompileStep )
			*peCompileStep = (PuzzleCompileSteps)G32( out + 4 );
		if ( pstrFailedProcess )
			*pstrFailedProcess = PM_GetString( out + 8 );
		PM_Free( G32( out + 8 ) );
		return flProgress;
	}
	virtual void GetTagsForCurrentPuzzle( CUtlVector< const char * > &vecTags )
	{
		uint32_t self = Self();
		// a CUtlVector: memory, allocated, grow size, count, elements
		CTemporary tags( 20 );
		PM_Virtual( self, GET_TAGS_FOR_CURRENT_PUZZLE, 1, tags );
		for ( uint32_t i = 0; i < G32( tags + 12 ); i++ )
			vecTags.AddToTail( S( G32( G32( tags ) + 4 * i ) ) );
		PM_Free( G32( tags ) );
	}
	virtual bool RequestQuitGame( PuzzleMakerQuitReason_t reason ) { return IsAsleep() || ( PM_Virtual( Self(), REQUEST_QUIT_GAME, 1, reason ) & 0xFF ) != 0; }
	virtual bool CanQuitGame() { return Ask( CAN_QUIT_GAME ); }
	virtual void QuitGame() { Do( QUIT_GAME ); }
	virtual void PostInit( CPuzzleMakerFrame *pFrame )
	{
		s_pFrame = pFrame;
		if ( IsAsleep() )
			return;
		uint32_t self = Self();
		PM_Virtual( self, POST_INIT, 1, PM_Interface( "Frame", pFrame ) );
	}
	virtual void LevelInitPreEntity() { if ( !IsAsleep() ) Do( LEVEL_INIT_PRE_ENTITY ); }
	virtual void LevelInitPostEntity()
	{
		s_bInLevel = true;
		if ( !IsAsleep() )
			Do( LEVEL_INIT_POST_ENTITY );
	}
	virtual void LevelShutdownPostEntity()
	{
		s_bInLevel = false;
		if ( IsAsleep() )
			engine->ClientCmd_Unrestricted( "unpause nomsg" );
		else
			Do( LEVEL_SHUTDOWN_POST_ENTITY );
	}
	virtual void Shutdown() { if ( !IsAsleep() ) Do( SHUTDOWN ); }
	virtual void LoadPuzzle_Dev( const char *name ) { Do( LOAD_PUZZLE_DEV, name ); }
	virtual void SavePuzzle_Dev( const char *name ) { Do( SAVE_PUZZLE_DEV, name ); }
	virtual void ExportPuzzle_Dev( const char *name ) { Do( EXPORT_PUZZLE_DEV, name ); }
	virtual void PublishPuzzle_Dev() { Do( PUBLISH_PUZZLE_DEV ); }
	virtual void AutoSave_Dev() { Do( AUTO_SAVE_DEV ); }
	virtual void UpdateSaveFileVersion( KeyValues *pKeyValues, const char *pFileName )
	{
		uint32_t self = Self();
		PM_Virtual( self, UPDATE_SAVE_FILE_VERSION, 2, PM_KeyValues( pKeyValues ), CTemporary( pFileName ) );
		PM_ForgetKeyValues( pKeyValues );
	}
	virtual bool IsInCoopSession() { return Ask( IS_IN_COOP_SESSION ); }
};

uint32_t CTranslatedPuzzleMaker::s_self;
CPuzzleMakerFrame *CTranslatedPuzzleMaker::s_pFrame;
vgui::IScheme *CTranslatedPuzzleMaker::s_pScheme;
bool CTranslatedPuzzleMaker::s_bInLevel;

static CTranslatedPuzzleMaker s_puzzleMaker;
IPuzzleMaker *g_pPuzzleMaker = &s_puzzleMaker;
