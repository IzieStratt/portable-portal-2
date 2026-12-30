// exports and imports the puzzle maker's own files in a polished build

#ifdef PORTAL2_POLISHED

#include "cbase.h"
#include <ctype.h>
#include <string>
#include "portal2/basemodpanel.h"
#include "portal2/vgenericconfirmation.h"
#include "puzzlemaker/puzzlemaker.h"
#include "filesystem.h"
#include "../platform/puzzles.h"
#include "puzzles.h"

// memdbgon must be the last include file in a .cpp file!!!
#include "tier0/memdbgon.h"

using namespace BaseModUI;

static const int MAX_PUZZLE_SIZE = 4 * 1024 * 1024;

static void ShowMessage( CBaseModFrame *pMenu, const char *pTitle, const std::string &text, GenericConfirmation::Callback_t pfnClosed )
{
	GenericConfirmation::Data_t data;
	data.pWindowTitle = pTitle;
	static wchar_t s_wszText[512];
	V_UTF8ToUnicode( text.c_str(), s_wszText, sizeof( s_wszText ) );
	data.pMessageTextW = s_wszText;
	data.bOkButtonEnabled = true;
	data.pfnOkCallback = pfnClosed;
	static_cast< GenericConfirmation * >( CBaseModPanel::GetSingleton().OpenWindow( WT_GENERICCONFIRMATION, pMenu, false ) )->SetUsageData( data );
}

// valve's parser takes a file that was cut short, and can read others through #include
static bool IsWhole( const std::string &text )
{
	static const char s_szRoot[] = "\"portal2_puzzle\"";
	size_t i = text.find_first_not_of( " \t\r\n" );
	if ( i == std::string::npos || text.compare( i, sizeof( s_szRoot ) - 1, s_szRoot ) )
		return false;
	int depth = 0;
	bool bClosed = false;
	for ( i += sizeof( s_szRoot ) - 1; i < text.size(); i++ )
	{
		char c = text[i];
		if ( isspace( (unsigned char)c ) )
			continue;
		if ( bClosed )
			return false;
		if ( c == '{' )
		{
			if ( ++depth > 16 )
				return false;
		}
		else if ( c == '}' && depth > 0 )
			bClosed = --depth == 0;
		else if ( c == '"' && depth > 0 )
		{
			while ( ++i < text.size() && text[i] != '"' )
			{
				if ( !text[i] )
					return false;
				i += text[i] == '\\';
			}
		}
		else
			return false;
	}
	return bClosed;
}

static void SetNumber( std::string &text, const char *pKey, uint64 value )
{
	char szValue[32];
	V_snprintf( szValue, sizeof( szValue ), "\"0x%016llX\"", value );
	std::string key = std::string( "\"" ) + pKey + "\"";
	size_t at = text.find( key );
	if ( at == std::string::npos )
	{
		text.insert( text.find( '{' ) + 1, "\n\t" + key + "\t\t" + szValue );
		return;
	}
	size_t begin = text.find( '"', at + key.size() );
	text.replace( begin, text.find( '"', begin + 1 ) + 1 - begin, szValue );
}

static std::string s_Imported;

bool Puzzles_IsImported( const char *pFileName )
{
	if ( s_Imported != pFileName )
		return false;
	s_Imported.clear();
	return true;
}

// returns what is wrong, or null
static const char *Import( std::string text )
{
	KeyValues *pPuzzle = new KeyValues( "Puzzle" );
	KeyValues::AutoDelete autoDelete( pPuzzle );
	pPuzzle->UsesEscapeSequences( true );
	int version = 0;
	if ( text.size() <= MAX_PUZZLE_SIZE && IsWhole( text ) && pPuzzle->LoadFromBuffer( "import", text.c_str() ) )
		version = pPuzzle->GetInt( "Version" );
	if ( version < 1 || pPuzzle->GetInt( "AppID" ) != 644 || !pPuzzle->GetString( "ChamberSize" )[0]
		|| !pPuzzle->FindKey( "Voxels" ) || !pPuzzle->FindKey( "Items" ) )
		return "This is not a Puzzle Maker file, or it is damaged.\nPuzzle Maker files end in .p2c.";
	if ( version > SAVE_FILE_VERSION_NUMBER )
		return "This puzzle was made with a newer version of the game.";

	// the save folder's name keeps its slash
	std::string folder = std::string( "puzzles/" ) + V_UnqualifiedFileName( engine->GetSaveDirName() );
	// the editor names a file after its creation time when it saves a restored autosave
	uint64 fileCreated = pPuzzle->GetUint64( "Timestamp_Created" );
	uint64 created = fileCreated ? fileCreated : time( NULL );
	std::string name;
	for ( ;; created++ )
	{
		name = folder + std::to_string( created );
		if ( !g_pFullFileSystem->FileExists( ( name + ".p2c" ).c_str() ) && !g_pFullFileSystem->FileExists( ( name + ".jpg" ).c_str() )
			&& !g_pFullFileSystem->FileExists( ( "maps/puzzlemaker/" + name.substr( 8 ) + ".bsp" ).c_str() ) )
			break;
	}
	if ( created != fileCreated )
	{
		SetNumber( text, "Timestamp_Created", created );
		// a copy is a puzzle of its own on the workshop
		SetNumber( text, "FileID", 0 );
	}

	// writes to "MOD" go to the update folder, not where the editor saves
	g_pFullFileSystem->CreateDirHierarchy( folder.c_str() );
	CUtlBuffer buffer( text.data(), text.size(), CUtlBuffer::READ_ONLY );
	name += ".p2c";
	if ( !g_pFullFileSystem->WriteFile( name.c_str(), NULL, buffer ) )
		return "The puzzle could not be saved.";
	s_Imported = name;
	return NULL;
}

void Puzzles_Import()
{
	Puzzles_Choose( MAX_PUZZLE_SIZE );
}

void Puzzles_FinishImport( CBaseModFrame *pMenu, void ( *pfnClosed )() )
{
	static std::string s_Text;
	if ( !Puzzles_TakeChosen( []( const char *pData, int size ) { s_Text.assign( pData, size ); } ) )
		return;
	const char *pError = Import( s_Text );
	if ( pError )
		ShowMessage( pMenu, "Import Test Chamber", pError, pfnClosed );
	else
		CBaseModPanel::GetSingleton().OpenWindow( WT_EDITORCHAMBERLIST, pMenu, true );
}

void Puzzles_Export( const char *pFileName, CBaseModFrame *pMenu, void ( *pfnClosed )() )
{
	CUtlBuffer buffer;
	if ( !g_pFullFileSystem->ReadFile( pFileName, NULL, buffer ) )
	{
		ShowMessage( pMenu, "Export Test Chamber", "The puzzle could not be read.", pfnClosed );
		return;
	}
	const char *pName = V_UnqualifiedFileName( pFileName );
	Puzzles_Download( pName, buffer.Base(), buffer.TellPut() );
	ShowMessage( pMenu, "Export Test Chamber", std::string( "Your browser saves the puzzle as " ) + pName + ".\n\n"
		"To open it in Portal 2 on a computer, put it in the folder portal2/puzzles inside the game's folder, "
		"in the folder there that has a number for a name.", pfnClosed );
}

#endif
