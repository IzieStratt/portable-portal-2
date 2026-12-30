// Closes the browser without quitting the game, and checks that what the game wrote is there the next time:
//   node tools/tests/browser/kept.mjs [CONTENT] [MAP]
import { mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/home' ), map ] = process.argv.slice( 2 );
const profile = mkdtempSync( join( root, 'build_browser/profile-' ) );
let game, failed = 0;

function check( name, passed, detail = '' )
{
	failed += !passed;
	console.log( `${ passed ? 'ok  ' : 'FAIL' } ${ name } ${ detail }` );
}

async function open( port )
{
	game = await start( content, { verbose: false, map, profile, port } );
	await game.waitFor( /^Redownloading all lightmaps/, 240 );
	await sleep( 5000 );
}

async function run( ...commands )
{
	for ( const command of commands )
	{
		await game.command( command );
		await sleep( 1500 );
	}
}

async function answer( command, pattern )
{
	const from = game.lines.length;
	await game.command( command );
	return game.waitFor( pattern, 10, from );
}

// the size of every file in /game that is not the server's. the ones in memory are lost with the page
const written = () => game.evaluate( `( () => {
	const { FS } = Module, stored = {}, lost = {};
	const list = ( folder ) => {
		for ( const name of FS.readdir( folder ) )
		{
			const path = folder + '/' + name;
			if ( name === '.' || name === '..' || path === '/game/portal2/puzzles' || path === '/game/portal2/SAVE' )
				continue;
			const { mode } = FS.lstat( path );
			if ( ( mode & 0o170000 ) === 0o040000 )
				list( path );
			else if ( ( mode & 0o170000 ) !== 0o120000 )
				lost[path] = FS.stat( path ).size;
			else if ( !FS.readlink( path ).startsWith( '/server/' ) )
				stored[path] = FS.stat( path ).size;
		}
	};
	list( '/game' );
	return { stored, lost };
} )()` );

const settings = [ [ 'sensitivity', '7.5' ], [ 'sv_unlockedchapters', '4' ], [ 'mat_forceaniso', '16' ], [ 'gpu_level', '1' ], [ 'mat_queue_mode', '0' ] ];
async function checkSettings( when )
{
	for ( const [ name, value ] of settings )
	{
		const line = await answer( name, new RegExp( `^"${ name }" = ` ) );
		check( `${ when }: ${ name }`, line.includes( `= "${ value }"` ), line );
	}
	const line = await answer( 'bind k', /^"k"/ );
	check( `${ when }: a key`, line.includes( '= "say kept"' ), line );
}

try
{
	await open();
	// the second picture of the same name renames the first
	await run( 'record kept', 'jpeg twice', 'jpeg twice', 'stop', 'host_writeconfig mine', ...settings.map( ( pair ) => pair.join( ' ' ) ), 'bind k "say kept"', 'mat_savechanges' );
	await sleep( 3000 );
	const before = await written();
	console.log( 'stored', JSON.stringify( before.stored ), '\nlost', JSON.stringify( before.lost ) );
	const names = Object.keys( before.stored );
	for ( const pattern of [ /\/kept\.dem$/, /\/twice\.jpg$/, /\/twice_\d+\.jpg$/, /\/cfg\/mine\.cfg$/, /\/cfg\/config\.cfg$/ ] )
		check( `the game writes ${ pattern.source }`, names.some( ( name ) => pattern.test( name ) && before.stored[name] ) );
	const lost = Object.keys( before.lost ).filter( ( path ) => !/\/(console\.log|textwindow_temp\.html|meminfo\.txt|demoheader\.tmp|steam_appid\.txt|glshaders\.cfg|.*\.cache)$/.test( path ) );
	check( 'nothing else is lost', !lost.length, `${ lost }` );
	const { port } = game;
	await game.close();
	await sleep( 2000 );

	await open( port );
	const after = await written();
	const gone = names.filter( ( name ) => !( name in after.stored ) );
	check( 'every file is there after the browser closed', names.length > 0 && !gone.length, `${ gone }` );
	await checkSettings( 'after the browser closed' );
	const from = game.lines.length;
	await run( 'playdemo kept' );
	const played = await game.waitFor( /Playing demo|ERROR.*demo|not a demo/i, 60, from );
	check( 'the demo plays', /Playing demo/i.test( played ), played );
}
catch ( error )
{
	check( 'the game kept running', false, `${ error }\n${ game?.lines.slice( -8 ).join( '\n' ) }` );
}
await game?.close();
rmSync( profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 } );
process.exit( failed ? 1 : 0 );
