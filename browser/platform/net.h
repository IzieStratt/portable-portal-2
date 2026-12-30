#pragma once

#include <string>
#include <vector>

// what the game's console command room_message shows
enum
{
	ROOM_NO_MESSAGE,
	ROOM_WAITING,
	ROOM_JOINING,
	ROOM_FULL,
	ROOM_HOST_GONE,
	ROOM_NO_CONNECTION,
	ROOM_BAD_LINK,
};

// changes the launch options when the page can have a room, and joins the one that its address names
void Net_Start( std::vector< std::string > &options );

// returns a console command that brings the players together, once both games can start
std::string Net_Frame( class IVEngineClient *pEngine );

// whether a room can reach other computers
bool Net_HasRooms();

// opens a new room and starts the level when a guest arrives
void Net_CreateRoom( const char *pLevel );
void Net_LeaveRoom();
std::string Net_GetLink();
void Net_CopyLink();
bool Net_IsLinkCopied();

// another player depends on this page, so its game has to go on while the page is hidden
bool Net_InRoom();
bool Net_IsPageHidden();
