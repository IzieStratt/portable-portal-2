// Saves the game, closes the browser, opens it again and loads:
//   node tools/tests/browser/saves.mjs [CONTENT] [MAP]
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

async function place()
{
	const from = game.lines.length;
	// the page drops a line that repeats the one before it
	await game.command( `echo ${ from }; getpos` );
	return ( await game.waitFor( /setpos/, 10, from ) ).match( /-?\d+\.\d+/g ).slice( 0, 2 ).map( Number );
}

// the time of every save, in seconds
const saves = () => game.evaluate( `Object.fromEntries( Module.FS.readdir( '/game/portal2/SAVE/0' ).filter( ( name ) => name.endsWith( '.sav' ) ).map(
	( name ) => [ name, Number( Module.FS.stat( '/game/portal2/SAVE/0/' + name ).mtime ) ] ) )` );

async function save( name )
{
	await game.command( `save ${ name }` );
	await sleep( 3000 );
}

const near = ( a, b ) => a.every( ( value, i ) => Math.abs( value - b[i] ) < 2 );

try
{
	await open();
	const first = await place();
	// the older save comes last in the alphabet
	await save( 'older' );
	await game.command( 'sv_cheats 1' );
	await game.command( `setpos ${ first[0] + 40 } ${ first[1] }` );
	await sleep( 1000 );
	const second = await place();
	await save( 'newer' );
	// each quick save renames the one before it, and the third replaces a file that way
	for ( let i = 0; i < 3; i++ )
		await save( 'quick' );
	const before = await saves();
	check( 'the game saves', [ 'older.sav', 'newer.sav', 'quick.sav', 'quick01.sav' ].every( ( name ) => name in before ), JSON.stringify( before ) );
	const { port } = game;
	await game.close();
	await sleep( 3000 );

	await open( port );
	const after = await saves();
	check( 'every save is there after the browser closed, with its time', Object.keys( before ).length > 0
		&& Object.entries( before ).every( ( [ name, time ] ) => Math.abs( after[name] - time ) <= 2 ), JSON.stringify( after ) );
	for ( const [ name, where ] of [ [ 'newer', second ], [ 'older', first ] ] )
	{
		const from = game.lines.length;
		await game.command( `load ${ name }` );
		await game.waitFor( /^Redownloading all lightmaps/, 120, from );
		await sleep( 3000 );
		const now = await place();
		check( `${ name } loads where it was saved`, near( now, where ) && !near( first, second ), `${ now }, saved at ${ where }` );
	}
}
catch ( error )
{
	check( 'the game kept running', false, `${ error }\n${ game?.lines.slice( -8 ).join( '\n' ) }` );
}
await game?.close();
rmSync( profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 } );
process.exit( failed ? 1 : 0 );
