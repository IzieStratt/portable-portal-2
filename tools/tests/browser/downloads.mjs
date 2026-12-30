// Measures what the page downloads and how long loading takes: a first visit to a level, a change to another level, and
// a second visit with the same browser profile:
//   node tools/tests/browser/downloads.mjs [CONTENT] [FIRST MAP] [SECOND MAP]
import { mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/retail' ), first = 'sp_a2_laser_stairs', second = 'sp_a2_dual_lasers' ] = process.argv.slice( 2 );
// storage belongs to an address, so both visits need the same one
const port = 8790;
const profile = mkdtempSync( join( root, 'build_browser/profile-' ) );
const seen = new Set();
let game, failed = 0;

async function measure( name, begin )
{
	const from = { ...game.downloads, lines: game.lines.length, list: game.downloads.list.length }, begun = Date.now();
	await begin?.();
	// the engine prints this when it first draws a level
	await game.waitFor( /^Redownloading all lightmaps/, 240, begin ? from.lines : 0 );
	const seconds = ( Date.now() - ( begin ? begun : game.begun ) ) / 1000;
	// what the first seconds of play still fetch
	await sleep( 8000 );
	const list = game.downloads.list.slice( begin ? from.list : 0 );
	const again = list.filter( ( { key } ) => seen.has( key ) );
	list.forEach( ( { key } ) => seen.add( key ) );
	const mb = ( some ) => ( some.reduce( ( sum, { bytes } ) => sum + bytes, 0 ) / 1e6 ).toFixed( 1 );
	console.log( `${ name }: draws after ${ seconds.toFixed( 1 ) } s, ${ mb( list ) } MB in ${ list.length } requests, of which ${ mb( again ) } MB again` );
	const files = Map.groupBy( list, ( { key } ) => key.replace( /^\d+ /, '' ).replace( /\?.*/, '' ) );
	for ( const [ path, some ] of [ ...files ].sort( ( a, b ) => mb( b[1] ) - mb( a[1] ) ).slice( 0, 12 ) )
		console.log( `  ${ mb( some ).padStart( 6 ) } MB in ${ some.length } requests: ${ path }` );
	await game.memory( name );
}

try
{
	game = await start( content, { verbose: false, map: first, profile, port } );
	await measure( `first visit, ${ first }` );
	await measure( `change to ${ second }`, () => game.command( `map ${ second }` ) );
	await measure( `back to ${ first }`, () => game.command( `map ${ first }` ) );
	await game.close();
	game = await start( content, { verbose: false, map: first, profile, port } );
	await measure( `second visit, ${ first }` );
}
catch ( error )
{
	failed = 1;
	console.log( `FAIL ${ error }\n${ game.lines.slice( -8 ).join( '\n' ) }` );
}
await game.close();
rmSync( profile, { recursive: true, force: true } );
process.exit( failed );
