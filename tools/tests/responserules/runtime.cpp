// Headless host for the source runtime, using native SDK filesystem and parsing.
#include "tier0/platform.h"
#include "tier0/icommandline.h"
#include "tier1/interface.h"
#include "tier1/utlbuffer.h"
#include "tier1/strtools.h"
#include "tier1/characterset.h"
#include "vstdlib/random.h"
#include "responserules/runtime/rrbase.h"
#include "responserules/response_system.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>
#include <initializer_list>
#include "tokenizer.h"

class Host : public ResponseRules::IEngineEmulator
{
public:
	IFileSystem *filesystem = nullptr;
	CUniformRandomStream random;
	const char *ParseFile( const char *data, char *token, int maxlen ) override
	{
		NOTE_UNUSED( maxlen );
		return RR_Parse( data, token );
	}
	IFileSystem *GetFilesystem() override { return filesystem; }
	IUniformRandomStream *GetRandomStream() override { return &random; }
	ICommandLine *GetCommandLine() override { return CommandLine(); }
	byte *LoadFileForMe( const char *filename, int *length ) override
	{
		CUtlBuffer buffer;
		if ( !filesystem->ReadFile( filename, "GAME", buffer ) ) { *length = 0; return nullptr; }
		*length = buffer.TellPut();
		auto result = static_cast<byte *>( malloc( *length + 1 ) );
		memcpy( result, buffer.Base(), *length );
		result[*length] = 0;
		return result;
	}
	void FreeFile( byte *buffer ) override { free( buffer ); }
} host;

ResponseRules::IEngineEmulator *ResponseRules::IEngineEmulator::s_pSingleton = &host;

class Rules : public ResponseRules::CResponseSystem
{
public:
	using CResponseSystem::LoadRuleSet;
	const char *GetScriptFile() override { return "scripts/talker/response_rules.txt"; }
	void PrecacheResponses( bool ) override {}
	void Release() override {}
};

int main( int argc, char **argv )
{
	assert( argc == 3 );
	CommandLine()->CreateCmdLine( argc, argv );
	void *module = dlopen( argv[1], RTLD_NOW | RTLD_LOCAL );
	if ( !module ) { fprintf( stderr, "%s\n", dlerror() ); return 1; }
	auto factory = reinterpret_cast<CreateInterfaceFn>( dlsym( module, "CreateInterface" ) );
	assert( factory );
	host.filesystem = static_cast<IFileSystem *>( factory( FILESYSTEM_INTERFACE_VERSION, nullptr ) );
	assert( host.filesystem );
	assert( host.filesystem->Connect( factory ) );
	assert( host.filesystem->Init() == INIT_OK );
	host.filesystem->AddSearchPath( argv[2], "GAME" );
	{
		Rules rules;
		rules.LoadRuleSet( "scripts/talker/response_rules.txt" );
		for ( bool egg : { false, true } )
		{
			ResponseRules::CriteriaSet criteria;
			criteria.AppendCriteria( "concept", "TLK_PLAYER_TAUNT" );
			criteria.AppendCriteria( "is_eggbot", egg ? "1" : "0" );
			criteria.AppendCriteria( "is_ballbot", egg ? "0" : "1" );
			criteria.AppendCriteria( "taunt_partner", "0" );
			criteria.AppendCriteria( "force_taunt", "highFive" );
			ResponseRules::CRR_Response response;
			assert( rules.FindBestResponse( criteria, response ) );
			char scene[512];
			response.GetResponse( scene, sizeof( scene ) );
			const char *expected = egg ? "scenes/player/eggbot/taunt_highfive_initiate.vcd" :
				"scenes/player/ballbot/taunt_highfive_initiate.vcd";
			assert( !Q_stricmp( scene, expected ) );
			assert( response.GetType() == ResponseRules::RESPONSE_SCENE );
			assert( response.GetParams()->m_pFollowup && response.GetParams()->m_pFollowup->IsValid() );
			assert( !Q_stricmp( response.GetParams()->m_pFollowup->followup_concept, "teamtaunt_idle" ) );
			printf( "%s\n", scene );
			criteria.AppendCriteria( "taunt_partner", "1" );
			assert( rules.FindBestResponse( criteria, response ) );
			response.GetResponse( scene, sizeof( scene ) );
			expected = egg ? "scenes/player/eggbot/taunt_highfive_success.vcd" :
				"scenes/player/ballbot/taunt_highfive_success.vcd";
			assert( !Q_stricmp( scene, expected ) );
			printf( "%s\n", scene );
			criteria.AppendCriteria( "concept", "THIS_CONCEPT_DOES_NOT_EXIST" );
			assert( !rules.FindBestResponse( criteria, response ) );
		}
	}
	host.filesystem->Shutdown();
	host.filesystem->Disconnect();
	puts( "Retail robot rules, distinct responses and unknown-concept control passed" );
}
