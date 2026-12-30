// Imports puzzles from desktop Portal 2 into the Puzzle Maker of a polished build, and exports one again:
//   node tools/tests/browser/puzzles.mjs CONTENT [PICTURES]
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content, pictures ] = process.argv.slice( 2 );
const puzzles = join( root, 'tools/tests/puzzlemaker/puzzles' );
const read = ( name ) => readFileSync( join( puzzles, name ), 'latin1' );
const puzzle = read( '1529333920.p2c' );
const downloads = mkdtempSync( join( root, 'build_browser/downloads-' ) );
if ( pictures )
	mkdirSync( pictures, { recursive: true } );

// the system's file picker does not open in a hidden browser, so the test keeps the element that would open it
const before = `HTMLInputElement.prototype.click = function() { window.picker = navigator.userActivation.isActive && this; };`;
const game = await start( content, { verbose: false, map: '', before } );
let failed = 0, shots = 0;
function check( name, passed, detail = '' )
{
	failed |= !passed;
	console.log( `${ passed ? 'ok  ' : 'FAIL' } ${ name } ${ passed ? '' : detail }` );
}
const picture = async ( name ) => pictures && game.screenshot( join( pictures, `${ shots++ }-${ name }.png` ) );
async function click( x, y )
{
	const mouse = ( type, extra ) => game.send( 'Input.dispatchMouseEvent', { type, x, y, ...extra } );
	await mouse( 'mouseMoved' );
	await sleep( 800 );
	await mouse( 'mousePressed', { button: 'left', buttons: 1, clickCount: 1 } );
	await sleep( 300 );
	await mouse( 'mouseReleased', { button: 'left', clickCount: 1 } );
	await sleep( 2500 );
}
const saved = () => game.evaluate( `( () => {
	const folder = '/game/portal2/puzzles/0', found = {};
	try { for ( const name of Module.FS.readdir( folder ) ) if ( name.endsWith( '.p2c' ) ) found[name] = Array.from( Module.FS.readFile( folder + '/' + name ), ( byte ) => String.fromCharCode( byte ) ).join( '' ); } catch {}
	return found;
} )()` );
async function choose( text )
{
	await game.evaluate( 'window.picker = null' );
	await click( 270, 326 );
	if ( !await game.evaluate( '!!window.picker' ) )
		throw new Error( 'Import opened no file picker, or not in time for the click to count' );
	await game.evaluate( `( () => {
		const files = new DataTransfer();
		files.items.add( new File( [ Uint8Array.from( ${ JSON.stringify( text ) }, ( letter ) => letter.charCodeAt( 0 ) ) ], 'a file.p2c' ) );
		picker.files = files.files;
		picker.dispatchEvent( new Event( 'change' ) );
	} )()` );
	await sleep( 4000 );
}

try
{
	await game.waitFor( /^STATS/ );
	await sleep( 40000 );
	await game.command( 'cm_play_intro_video 0' );
	await game.send( 'Browser.setDownloadBehavior', { behavior: 'allow', downloadPath: downloads }, '' );
	await click( 312, 407 );
	await picture( 'menu' );

	const damaged = {
		'another file': read( 'README.md' ),
		'an empty file': '',
		'half a puzzle': puzzle.slice( 0, puzzle.length / 2 ),
		'a puzzle that ends in the middle of a word': puzzle.slice( 0, -20 ),
		'a puzzle without items': puzzle.replace( /\t"Items"[^]*?\n\t}\n/, '' ),
		'a puzzle that includes another file': `#include "cfg/config.cfg"\n${ puzzle }`,
		'a file of 5 MB': puzzle.padEnd( 5 << 20 ),
	};
	for ( const [ name, text ] of Object.entries( damaged ) )
	{
		await choose( text );
		await picture( 'refused' );
		// closes the message
		await click( 187, 637 );
		const found = Object.keys( await saved() );
		check( `refuses ${ name }`, !found.length, found.join() );
	}

	await choose( puzzle );
	await picture( 'imported' );
	check( 'imports a puzzle without changing it', ( await saved() )['1529333920.p2c'] === puzzle );

	// the import opens the list with the puzzle selected. rename, delete and export are the last three buttons
	await click( 574, 637 );
	await picture( 'exported' );
	const name = readdirSync( downloads ).join();
	check( 'exports it under its own name', name === '1529333920.p2c', name );
	check( 'exports the same bytes', readFileSync( join( downloads, name ), 'latin1' ) === puzzle );
	await click( 187, 637 );
	await picture( 'after-export' );
	await click( 270, 637 );
	await picture( 'back' );

	await choose( puzzle );
	await picture( 'imported-again' );
	const found = await saved();
	check( 'a second import keeps the first', found['1529333920.p2c'] === puzzle );
	check( 'and adds a copy with its own name, time and no workshop link', found['1529333921.p2c'] === puzzle
		.replace( '0x000000005B27C8A0', '0x000000005B27C8A1' ).replace( '0x00000000545F1E9D', '0x0000000000000000' ), Object.keys( found ).join() );
	// the list opens with the copy selected, so export takes it
	await click( 574, 637 );
	await picture( 'exported-copy' );
	check( 'the copy is selected after its import', readdirSync( downloads ).includes( '1529333921.p2c' ), readdirSync( downloads ).join() );
	const errors = game.lines.filter( ( line ) => /^(EXCEPTION|LOG|Aborted)/.test( line ) );
	check( 'no errors', !errors.length, errors.slice( 0, 3 ).join( ' | ' ) );
}
catch ( error )
{
	await picture( 'failed' );
	check( 'finished', false, `${ error }\n${ game.lines.slice( -8 ).join( '\n' ) }` );
}
await game.close();
rmSync( downloads, { recursive: true } );
process.exit( failed );
