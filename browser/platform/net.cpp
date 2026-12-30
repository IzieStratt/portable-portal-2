// the game's udp sockets, for games with another player. net.js carries the packets

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>
#include <algorithm>
#include <atomic>
#include <deque>
#include <mutex>
#include <utility>
#include <emscripten.h>
#include "tier0/platform.h"
#include "cdll_int.h"
#include "net.h"

extern "C" int __real_socket( int family, int type, int protocol );
extern "C" int __real_bind( int fd, const sockaddr *pAddress, socklen_t size );
extern "C" int __real_setsockopt( int fd, int level, int option, const void *pValue, socklen_t size );
extern "C" int __real_ioctl( int fd, int request, ... );
extern "C" ssize_t __real_sendto( int fd, const void *pData, size_t size, int flags, const sockaddr *pTo, socklen_t toSize );
extern "C" ssize_t __real_recvfrom( int fd, void *pData, size_t size, int flags, sockaddr *pFrom, socklen_t *pFromSize );
extern "C" int __real_close( int fd );
extern "C" int __real_open( const char *pPath, int flags, ... );

struct Packet_t
{
	sockaddr_in m_From;
	std::vector< char > m_Data;
};

struct Socket_t
{
	bool m_bOpen;
	int m_nPort;
	std::deque< Packet_t > m_Packets;
};

// far above every file
static const int FIRST_SOCKET = 1 << 20;
static Socket_t s_Sockets[8];
static std::mutex s_SocketLock;
static bool s_bNetwork, s_bInRoom;
static std::atomic< bool > s_bPageHidden;

bool Net_InRoom() { return s_bInRoom; }
bool Net_IsPageHidden() { return s_bPageHidden; }

static Socket_t *FindSocket( int fd )
{
	return fd >= FIRST_SOCKET && fd < FIRST_SOCKET + 8 ? &s_Sockets[fd - FIRST_SOCKET] : NULL;
}

#ifdef PORTAL2_POLISHED
extern "C" int Net_Look();
extern "C" void Net_Join( int hosting, int create );
extern "C" void Net_Leave();
extern "C" char *Net_Link();
extern "C" void Net_Copy();
extern "C" void Net_Hello();
extern "C" void Net_Send( int fromPort, unsigned int to, int toPort, void *pData, int size );

static bool s_bHasRooms, s_bHosting, s_bStarted, s_bPlayed, s_bLinkCopied;
static std::string s_Level;
static int s_nMessage = ROOM_NO_MESSAGE;
// when the game last had what it waits for
static double s_flGood;
static std::atomic< bool > s_bGuestWaits, s_bGuestReturned, s_bHostAnswered, s_bHostReady, s_bLevelRuns, s_bConnected, s_bFull, s_bCopied;

static void JoinRoom( const char *pLevel, bool bCreate )
{
	s_bHosting = pLevel != NULL;
	s_Level = pLevel ? pLevel : "";
	s_bStarted = s_bPlayed = s_bLinkCopied = false;
	s_bGuestWaits = s_bGuestReturned = s_bHostAnswered = s_bHostReady = s_bLevelRuns = s_bConnected = s_bFull = s_bCopied = false;
	s_flGood = emscripten_get_now();
	s_bInRoom = true;
	Net_Join( s_bHosting, bCreate );
}

void Net_Start( std::vector< std::string > &options )
{
	int found = Net_Look();
	s_bHasRooms = found & 1;
	s_bNetwork = found & 3;
	if ( !s_bNetwork )
		return;
	options.erase( std::remove( options.begin(), options.end(), "-noip" ), options.end() );
	// the engine only lets players in whose copy of this file is the same. here the client is part of the program
	mkdir( "/game/portal2/bin", 0777 );
	int file = __real_open( "/game/portal2/bin/client.so", O_CREAT | O_TRUNC | O_WRONLY, 0666 );
	write( file, __DATE__ __TIME__, sizeof( __DATE__ __TIME__ ) );
	__real_close( file );
	if ( !( found & 2 ) )
		return;
	if ( !( found & 4 ) )
	{
		s_nMessage = ROOM_BAD_LINK;
		return;
	}
	auto map = std::find( options.begin(), options.end(), "+map" );
	if ( map == options.end() )
	{
		s_nMessage = ROOM_JOINING;
		return JoinRoom( NULL, false );
	}
	// the level starts when the guest arrives, because the game gives up on a partner who is 10 seconds late
	std::string level = map[1];
	options.erase( map, map + 2 );
	JoinRoom( level.c_str(), false );
}

bool Net_HasRooms() { return s_bHasRooms; }

void Net_CreateRoom( const char *pLevel )
{
	Net_LeaveRoom();
	JoinRoom( pLevel, true );
}

void Net_LeaveRoom()
{
	if ( s_bInRoom )
		Net_Leave();
	s_bInRoom = false;
}

std::string Net_GetLink()
{
	char *pLink = Net_Link();
	std::string link = pLink;
	free( pLink );
	return link;
}

void Net_CopyLink() { Net_Copy(); }
bool Net_IsLinkCopied() { return s_bLinkCopied; }

static std::string ShowMessage( int message ) { return "room_message " + std::to_string( message ) + "\n"; }

static std::string Leave( int message )
{
	Net_LeaveRoom();
	return ShowMessage( message );
}

static std::string RoomFrame( IVEngineClient *pEngine )
{
	static double s_flLast;
	double flNow = emscripten_get_now();
	// while the game starts or the computer sleeps, nothing here can answer
	if ( flNow - s_flLast > 5000 )
		s_flGood = flNow;
	s_flLast = flNow;
	bool bReturned = s_bGuestReturned.exchange( false ), bInGame = pEngine->IsInGame();
	s_bLevelRuns = bInGame && !bReturned;
	s_bPlayed |= bInGame;
	if ( bInGame && s_bHosting )
	{
		s_Level = pEngine->GetLevelNameShort();
		// the server still counts the guest's old page as a player. the level starts again below, as for a new guest
		if ( bReturned )
		{
			s_bStarted = s_bPlayed = false;
			return "disconnect\n";
		}
	}
	if ( pEngine->IsConnected() || pEngine->IsDrawingLoadingImage() )
	{
		s_flGood = flNow;
		return "";
	}
	if ( s_bStarted )
	{
		// between two levels the game is not connected for a moment. the game itself says why it ended
		if ( flNow - s_flGood > ( s_bPlayed ? 3000 : 15000 ) )
			Net_LeaveRoom();
		return "";
	}
	if ( s_bFull )
		return Leave( ROOM_FULL );
	if ( s_bHosting ? s_bConnected.load() : s_bHostAnswered.exchange( false ) )
		s_flGood = flNow;
	else if ( flNow - s_flGood > ( s_bHosting ? 60000 : 15000 ) )
		return Leave( s_bConnected ? ROOM_HOST_GONE : ROOM_NO_CONNECTION );
	if ( s_bHosting ? s_bGuestWaits.exchange( false ) : s_bHostReady.exchange( false ) )
	{
		s_bStarted = true;
		s_flGood = flNow;
		// a message stays open while a level loads
		return ShowMessage( ROOM_NO_MESSAGE ) + ( s_bHosting ? "maxplayers 2; map " + s_Level : "connect 10.0.0.1:27015" ) + "\n";
	}
	if ( !s_bHosting && s_bConnected )
		Net_Hello();
	if ( s_bCopied && !s_bLinkCopied )
	{
		s_bLinkCopied = true;
		return ShowMessage( ROOM_WAITING );
	}
	return "";
}

std::string Net_Frame( IVEngineClient *pEngine )
{
	static double s_flNext;
	if ( emscripten_get_now() < s_flNext )
		return "";
	// also leaves the menu time to open
	bool bFirst = !s_flNext;
	s_flNext = emscripten_get_now() + 1000;
	// and the start screen covers messages until a click
	if ( bFirst || ( s_nMessage != ROOM_NO_MESSAGE && pEngine->IsDrawingLoadingImage() ) )
		return "";
	if ( s_nMessage != ROOM_NO_MESSAGE )
		return ShowMessage( std::exchange( s_nMessage, ROOM_NO_MESSAGE ) );
	return s_bInRoom ? RoomFrame( pEngine ) : "";
}

// returns whether the host's level runs
extern "C" EMSCRIPTEN_KEEPALIVE int Page_Guest( int returned )
{
	if ( returned )
	{
		s_bGuestReturned = true;
		s_bLevelRuns = false;
	}
	s_bGuestWaits = !s_bLevelRuns;
	return s_bLevelRuns;
}

extern "C" EMSCRIPTEN_KEEPALIVE void Page_HostAnswer( int ready )
{
	s_bHostAnswered = true;
	s_bHostReady = ready;
}

extern "C" EMSCRIPTEN_KEEPALIVE void Page_Connected( int connected ) { s_bConnected = connected; }
extern "C" EMSCRIPTEN_KEEPALIVE void Page_RoomFull() { s_bFull = true; }
extern "C" EMSCRIPTEN_KEEPALIVE void Page_Copied() { s_bCopied = true; }
extern "C" EMSCRIPTEN_KEEPALIVE void Page_Hidden( int hidden ) { s_bPageHidden = hidden; }

extern "C" EMSCRIPTEN_KEEPALIVE void Page_Packet( int toPort, unsigned int from, int fromPort, const char *pData, int size )
{
	std::lock_guard< std::mutex > lock( s_SocketLock );
	for ( Socket_t &socket : s_Sockets )
	{
		// as a full socket does, this drops what the game does not read, such as while a level loads
		if ( !socket.m_bOpen || socket.m_nPort != toPort || socket.m_Packets.size() >= 1024 )
			continue;
		Packet_t packet = {};
		packet.m_From.sin_family = AF_INET;
		packet.m_From.sin_addr.s_addr = htonl( from );
		packet.m_From.sin_port = htons( fromPort );
		packet.m_Data.assign( pData, pData + size );
		socket.m_Packets.push_back( std::move( packet ) );
	}
}
#endif

extern "C" int __wrap_socket( int family, int type, int protocol )
{
	if ( !s_bNetwork || type != SOCK_DGRAM )
		return __real_socket( family, type, protocol );
	std::lock_guard< std::mutex > lock( s_SocketLock );
	for ( int i = 0; i < 8; i++ )
	{
		if ( s_Sockets[i].m_bOpen )
			continue;
		s_Sockets[i] = { true };
		return FIRST_SOCKET + i;
	}
	errno = EMFILE;
	return -1;
}

extern "C" int __wrap_bind( int fd, const sockaddr *pAddress, socklen_t size )
{
	Socket_t *pSocket = FindSocket( fd );
	if ( !pSocket )
		return __real_bind( fd, pAddress, size );
	std::lock_guard< std::mutex > lock( s_SocketLock );
	int port = ntohs( ( (const sockaddr_in *)pAddress )->sin_port );
	auto taken = []( int wanted )
	{
		for ( const Socket_t &socket : s_Sockets )
		{
			if ( socket.m_bOpen && socket.m_nPort == wanted )
				return true;
		}
		return false;
	};
	if ( !port )
	{
		for ( port = 49152; taken( port ); )
			port++;
	}
	else if ( taken( port ) )
	{
		errno = EADDRINUSE;
		return -1;
	}
	pSocket->m_nPort = port;
	return 0;
}

extern "C" int __wrap_setsockopt( int fd, int level, int option, const void *pValue, socklen_t size )
{
	return FindSocket( fd ) ? 0 : __real_setsockopt( fd, level, option, pValue, size );
}

extern "C" int __wrap_ioctl( int fd, int request, ... )
{
	if ( FindSocket( fd ) )
		return 0;
	va_list list;
	va_start( list, request );
	void *pValue = va_arg( list, void * );
	va_end( list );
	return __real_ioctl( fd, request, pValue );
}

extern "C" int __wrap_close( int fd )
{
	Socket_t *pSocket = FindSocket( fd );
	if ( !pSocket )
		return __real_close( fd );
	std::lock_guard< std::mutex > lock( s_SocketLock );
	*pSocket = {};
	return 0;
}

extern "C" ssize_t __wrap_sendto( int fd, const void *pData, size_t size, int flags, const sockaddr *pTo, socklen_t toSize )
{
#ifdef PORTAL2_POLISHED
	if ( Socket_t *pSocket = FindSocket( fd ) )
	{
		// the page's thread frees it
		void *pCopy = malloc( size );
		memcpy( pCopy, pData, size );
		const sockaddr_in *pAddress = (const sockaddr_in *)pTo;
		Net_Send( pSocket->m_nPort, ntohl( pAddress->sin_addr.s_addr ), ntohs( pAddress->sin_port ), pCopy, size );
		return size;
	}
#endif
	return __real_sendto( fd, pData, size, flags, pTo, toSize );
}

extern "C" ssize_t __wrap_recvfrom( int fd, void *pData, size_t size, int flags, sockaddr *pFrom, socklen_t *pFromSize )
{
	Socket_t *pSocket = FindSocket( fd );
	if ( !pSocket )
		return __real_recvfrom( fd, pData, size, flags, pFrom, pFromSize );
	std::lock_guard< std::mutex > lock( s_SocketLock );
	if ( pSocket->m_Packets.empty() )
	{
		errno = EWOULDBLOCK;
		return -1;
	}
	const Packet_t &packet = pSocket->m_Packets.front();
	size = std::min( size, packet.m_Data.size() );
	memcpy( pData, packet.m_Data.data(), size );
	memcpy( pFrom, &packet.m_From, sizeof( packet.m_From ) );
	*pFromSize = sizeof( packet.m_From );
	pSocket->m_Packets.pop_front();
	return size;
}
