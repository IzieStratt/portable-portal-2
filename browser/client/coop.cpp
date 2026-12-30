// online co-op in a polished build. a room on the website stands in for steam's lobby and invitation

#ifdef PORTAL2_POLISHED

#include "cbase.h"
#include "portal2/basemodpanel.h"
#include "portal2/uigamedata.h"
#include "portal2/vgenericconfirmation.h"
#include "matchmaking/imatchframework.h"
#include "matchmaking/portal2/imatchext_portal2.h"
#include "../platform/net.h"

// memdbgon must be the last include file in a .cpp file!!!
#include "tier0/memdbgon.h"

using namespace BaseModUI;

static void ShowRoomMessage( int message );

static void CopyLink()
{
	Net_CopyLink();
	ShowRoomMessage( ROOM_WAITING );
}

static void ShowRoomMessage( int message )
{
	CBaseModPanel &panel = CBaseModPanel::GetSingleton();
	// an open one keeps the layout of its first text
	CBaseModFrame *pMessage = panel.GetWindow( WT_GENERICCONFIRMATION );
	if ( pMessage && !pMessage->NavigateBack() )
		pMessage->Close();
	if ( message == ROOM_NO_MESSAGE )
		return;

	GenericConfirmation::Data_t data;
	data.pWindowTitle = "#Portal2UI_PlayOnline";
	data.bOkButtonEnabled = message != ROOM_JOINING;
	data.bCancelButtonEnabled = message == ROOM_WAITING || message == ROOM_JOINING;
	data.pfnCancelCallback = Net_LeaveRoom;
	std::string text;
	switch ( message )
	{
	case ROOM_WAITING:
		text = Net_IsLinkCopied() ? "The link is copied. Send it to your friend:\n" : "Copy this link and send it to your friend:\n";
		text += Net_GetLink() + "\n\nThe game starts when your friend opens it.\nYour friend needs to have opened the site before.";
		data.pOkButtonText = "Copy Link";
		data.pfnOkCallback = CopyLink;
		break;
	case ROOM_JOINING: text = "Joining your friend's game..."; break;
	case ROOM_FULL: text = "This game already has two players."; break;
	case ROOM_HOST_GONE: text = "Your friend's game is not open.\nAsk your friend for a new link."; break;
	case ROOM_NO_CONNECTION: text = "There is no connection to the website.\nPlease try again later."; break;
	case ROOM_BAD_LINK: text = "This link does not work.\nAsk your friend for a new one."; break;
	}
	static wchar_t s_wszText[512];
	V_UTF8ToUnicode( text.c_str(), s_wszText, sizeof( s_wszText ) );
	data.pMessageTextW = s_wszText;
	pMessage = panel.OpenWindow( WT_GENERICCONFIRMATION, panel.GetWindow( panel.GetActiveWindowType() ), false );
	if ( pMessage )
		static_cast< GenericConfirmation * >( pMessage )->SetUsageData( data );
}

CON_COMMAND_F( room_message, "Shows what happens with the room of an online co-op game", FCVAR_HIDDEN )
{
	if ( args.ArgC() > 1 )
		ShowRoomMessage( atoi( args[1] ) );
}

bool CUIGameData::InitiateBrowserCoopPlay( char const *szType, char const *szGameMode )
{
	if ( !Net_HasRooms() || V_stricmp( szType, "playonline" ) || V_stricmp( szGameMode, "coop" ) )
		return false;
	CBaseModPanel::GetSingleton().PlayUISound( UISOUND_ACCEPT );
	// as in a lobby, calibration comes first for someone who has finished no level
	IPlayerLocal *pPlayer = g_pMatchFramework->GetMatchSystem()->GetPlayerManager()->GetLocalPlayer( XBX_GetActiveUserId() );
	const TitleData1 *pData = pPlayer ? (const TitleData1 *)pPlayer->GetPlayerTitleData( 0 ) : NULL;
	Net_CreateRoom( pData && ( pData->coop.mapbits[0] || pData->coop.mapbits[1] ) ? "mp_coop_lobby_3" : "mp_coop_start" );
	ShowRoomMessage( ROOM_WAITING );
	return true;
}

#endif
