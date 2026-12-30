// the video settings of a polished build. the page's window decides the size of the picture, so in place of the shape and
// the resolution there is a render scale, and the display mode is the page's own

#ifdef PORTAL2_POLISHED

#include "portal2/vvideo.h"
#include "portal2/vadvancedvideo.h"
#include "portal2/vhybridbutton.h"
#include "../platform/video.h"
#include "fmtstr.h"
#include "materialsystem/materialsystem_config.h"

// memdbgon must be the last include file in a .cpp file!!!
#include "tier0/memdbgon.h"

using namespace vgui;
using namespace BaseModUI;

static const int s_Scales[] = { 100, 75, 50 };

class BrowserVideo : public Video
{
	DECLARE_CLASS_SIMPLE( BrowserVideo, Video );

public:
	BrowserVideo( Panel *pParent, const char *pName ) : BaseClass( pParent, pName ), m_pScale( NULL ), m_pDisplayMode( NULL ), m_flNextCheck( 0 ) {}
	virtual void SetDefaults();

protected:
	virtual void ApplySchemeSettings( IScheme *pScheme );
	virtual void OnCommand( const char *pCommand );
	virtual void OnThink();

private:
	void ShowScale();

	BaseModHybridButton *m_pScale;
	BaseModHybridButton *m_pDisplayMode;
	float m_flNextCheck;
};

CBaseModFrame *BaseModUI::CreateBrowserVideo( Panel *pParent, const char *pName )
{
	return new BrowserVideo( pParent, pName );
}

void BrowserVideo::ApplySchemeSettings( IScheme *pScheme )
{
	BaseClass::ApplySchemeSettings( pScheme );
	m_pScale = m_drpResolution;
	m_pDisplayMode = m_drpDisplayMode;
	Panel *pAdvanced = FindChildByName( "BtnAdvanced" );
	if ( !m_pScale || !m_pDisplayMode || !m_drpAspectRatio || !pAdvanced )
		return;

	int x, top, row;
	m_drpAspectRatio->GetPos( x, top );
	m_pScale->GetPos( x, row );
	row -= top;
	m_drpAspectRatio->SetVisible( false );
	Panel *panels[] = { m_pScale, m_pDisplayMode, m_drpPowerSavingsMode, pAdvanced };
	for ( Panel *pPanel : panels )
	{
		if ( !pPanel )
			continue;
		int y;
		pPanel->GetPos( x, y );
		pPanel->SetPos( x, y - row );
	}
	// two players on one screen do not work here yet
	if ( m_drpSplitScreenDirection && m_drpPowerSavingsMode )
	{
		m_drpSplitScreenDirection->SetVisible( false );
		int y;
		pAdvanced->GetPos( x, y );
		pAdvanced->SetPos( x, y - row );
		m_drpPowerSavingsMode->SetNavDown( pAdvanced );
		pAdvanced->SetNavUp( m_drpPowerSavingsMode );
	}
	m_pScale->SetNavUp( pAdvanced );
	pAdvanced->SetNavDown( m_pScale );

	m_pScale->SetText( "Render scale" );
	for ( int i = 0; i < MAX_DYNAMIC_VIDEO_MODES; i++ )
	{
		char command[16], name[256];
		V_snprintf( command, sizeof( command ), "_res%c", '0' + i );
		if ( !m_pScale->GetListSelectionString( command, name, sizeof( name ) ) )
			continue;
		m_pScale->EnableListItem( name, false );
		if ( i >= ARRAYSIZE( s_Scales ) )
			continue;
		V_snprintf( name, sizeof( name ), "%d%%", s_Scales[i] );
		m_pScale->ModifySelectionString( command, name );
		m_pScale->ModifySelectionStringParms( command, "" );
		m_pScale->EnableListItem( name, true );
	}
	m_pDisplayMode->EnableListItem( "#L4D360UI_VideoOptions_Windowed_NoBorder", false );

	// the page keeps these two, so nothing of them is left to apply
	m_drpAspectRatio = m_drpResolution = m_drpDisplayMode = NULL;
	ShowScale();
	m_flNextCheck = 0;
	m_pScale->NavigateTo();
}

void BrowserVideo::ShowScale()
{
	m_pScale->SetCurrentSelection( CFmtStr( "%d%%", Page_GetRenderScale() ) );
}

void BrowserVideo::SetDefaults()
{
	Page_SetRenderScale( s_Scales[0] );
	if ( m_pScale )
		ShowScale();
	m_nPowerSavingsMode = m_nRecommendedPowerSavingsMode;
	SetPowerSavingsState();
	m_bDirtyValues = true;
}

void BrowserVideo::OnCommand( const char *pCommand )
{
	int scale = 0;
	if ( sscanf( pCommand, "_res%d", &scale ) == 1 )
		Page_SetRenderScale( s_Scales[clamp( scale, 0, ARRAYSIZE( s_Scales ) - 1 )] );
	else if ( !V_stricmp( pCommand, "#GameUI_Fullscreen" ) || !V_stricmp( pCommand, "#GameUI_Windowed" ) )
	{
		Page_SetFullscreen( !V_stricmp( pCommand, "#GameUI_Fullscreen" ) );
		m_flNextCheck = Plat_FloatTime() + 1;
	}
	else
		BaseClass::OnCommand( pCommand );
}

void BrowserVideo::OnThink()
{
	BaseClass::OnThink();
	// the window can change its size and the browser can leave full screen at any time
	const MaterialSystem_Config_t &config = materials->GetCurrentConfigForVideoCard();
	m_iResolutionWidth = config.m_VideoMode.m_Width;
	m_iResolutionHeight = config.m_VideoMode.m_Height;
	m_bWindowed = config.Windowed();
	m_bNoBorder = config.NoWindowBorder();
	if ( !m_pDisplayMode || Plat_FloatTime() < m_flNextCheck )
		return;
	m_flNextCheck = Plat_FloatTime() + 0.25f;
	m_pDisplayMode->SetCurrentSelection( Page_IsFullscreen() ? "#GameUI_Fullscreen" : "#GameUI_Windowed" );
}

// without the rows that do nothing useful in a browser
class BrowserAdvancedVideo : public CAdvancedVideo
{
	DECLARE_CLASS_SIMPLE( BrowserAdvancedVideo, CAdvancedVideo );

public:
	BrowserAdvancedVideo( Panel *pParent, const char *pName ) : BaseClass( pParent, pName ) {}

protected:
	virtual void ApplySchemeSettings( IScheme *pScheme );
	virtual void OnThink();
};

CBaseModFrame *BaseModUI::CreateBrowserAdvancedVideo( Panel *pParent, const char *pName )
{
	return new BrowserAdvancedVideo( pParent, pName );
}

void BrowserAdvancedVideo::ApplySchemeSettings( IScheme *pScheme )
{
	BaseClass::ApplySchemeSettings( pScheme );
	BaseModHybridButton *rows[] = { m_drpFiltering, m_drpShaderDetail, m_drpCPUDetail, m_drpModelDetail };
	for ( BaseModHybridButton *pRow : rows )
	{
		if ( !pRow )
			return;
	}
	if ( !m_drpAntialias || !m_drpVSync || !m_drpQueuedMode )
		return;

	int x, top, row;
	m_drpAntialias->GetPos( x, top );
	m_drpFiltering->GetPos( x, row );
	row -= top;
	m_drpAntialias->SetVisible( false );
	m_drpVSync->SetVisible( false );
	m_drpQueuedMode->SetVisible( false );
	const int count = ARRAYSIZE( rows );
	for ( int i = 0; i < count; i++ )
	{
		rows[i]->SetPos( x, top + i * row );
		rows[i]->SetNavUp( rows[( i + count - 1 ) % count] );
		rows[i]->SetNavDown( rows[( i + 1 ) % count] );
	}
}

void BrowserAdvancedVideo::OnThink()
{
	// the defaults would turn multicore rendering on
	m_bVSync = true;
	m_bTripleBuffered = false;
	m_iQueuedMode = 0;
	BaseClass::OnThink();
}

#endif
