// Measures sp_a2_laser_stairs: loading, downloads, memory, shaders and frame rate, then walks through a portal:
//   node tools/tests/browser/measure.mjs [CONTENT] [FOLDER FOR PICTURES] [WIDTH HEIGHT SCALE]
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/retail' ), pictures, width = 1280, height = 720, scale = 1 ] = process.argv.slice( 2 );
const begun = Date.now();
const game = await start( content, { verbose: false, map: 'sp_a2_laser_stairs', width: Number( width ), height: Number( height ), scale: Number( scale ) } );
const seconds = () => ( ( Date.now() - begun ) / 1000 ).toFixed( 1 );

async function commands( ...list )
{
	for ( const item of list )
		typeof item === 'number' ? await sleep( item * 1000 ) : await game.command( item );
}

// the second report after now covers only what happened since
async function report( name )
{
	let from = game.lines.length;
	await game.waitFor( /^STATS/, 30, from );
	from = game.lines.length;
	console.log( `${ name }: ${ ( await game.waitFor( /^STATS/, 30, from ) ).slice( 6 ) }` );
	if ( pictures )
		await game.screenshot( join( pictures, `${ name.replaceAll( ' ', '-' ) }.png` ) );
}

async function where()
{
	const from = game.lines.length;
	await game.command( 'getpos' );
	return ( await game.waitFor( /setpos/, 10, from ) ).match( /-?\d+\.\d+/g ).slice( 0, 3 ).map( Number );
}

let failed = 0;
try
{
	await game.waitFor( /^Redownloading all lightmaps/, 180 );
	console.log( `the level draws after ${ seconds() } s and ${ ( game.downloads.bytes / 1e6 ).toFixed() } MB in ${ game.downloads.requests } requests` );
	await report( 'start' );
	await commands( 'god', 'setpos -1120 -352 -20', 1, 'setpos 0 -150 -30', 6, 'setang 0 270 0', 1, '+attack', 0.3, '-attack', 2,
		'setang -2 11 0', 1, '+attack2', 0.3, '-attack2', 3, 'setang 0 -40 0', 2 );
	await report( 'portals' );
	await commands( 'mat_vsync 0', 'fps_max 0' );
	await report( 'portals without vsync' );
	await game.memory( 'after the portals' );
	await commands( 'mat_vsync 1', 'setpos 0 -330 -30', 'setang 0 270 0', 2 );
	const before = await where();
	await commands( '+forward', 1.2, '-forward', 1 );
	const after = await where();
	const passed = after[0] > before[0] + 150;
	failed += !passed;
	console.log( `${ passed ? 'ok  ' : 'FAIL' } walks through a portal: from ${ before } to ${ after }` );
	await report( 'after the portal' );
	console.log( `in all ${ ( game.downloads.bytes / 1e6 ).toFixed() } MB in ${ game.downloads.requests } requests` );
}
catch ( error )
{
	failed++;
	console.log( `FAIL ${ error }\n${ game.lines.slice( -8 ).join( '\n' ) }` );
}
const errors = game.lines.filter( ( line ) => /^(EXCEPTION|Aborted|webgl: a program|LOG )/.test( line ) );
console.log( `${ errors.length } drawing errors ${ errors[0] ?? '' }` );
await game.close();
process.exit( failed || errors.length ? 1 : 0 );
