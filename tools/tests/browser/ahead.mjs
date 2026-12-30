// Records which pieces of the game files each level reads, as lists that let the page fetch them before the game asks, and
// adds the shaders that it draws with to the list that the game prepares while it starts:
//   node tools/tests/browser/ahead.mjs CONTENT MAP...
// MAP can also be menu, for the main menu, or newchamber, for the Puzzle Maker's editor. record the menu first, because the
// editor's list has only what the menu did not read. the clicks that open it fit a polished build
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content, ...maps ] = process.argv.slice( 2 );
const PIECE = 512 << 10;
mkdirSync( join( content, 'ahead' ), { recursive: true } );
const shaderList = join( content, 'portal2/glshaders.cfg' );
// one entry for each pair of shaders, without its number
const entries = ( text ) => text.match( /\{\s*"vs"[^}]*\}/g ) ?? [];
let failed = 0;
for ( const map of maps )
{
	const path = join( content, `ahead/${ map }.txt` );
	// an old list would hide the order in which the game reads
	writeFileSync( path, '' );
	const game = await start( content, { verbose: false, map: [ 'menu', 'newchamber' ].includes( map ) ? '' : map } );
	let first = 0;
	try
	{
		// nothing in the log says that the menu is ready
		if ( [ 'menu', 'newchamber' ].includes( map ) )
			await sleep( 40000 );
		if ( map === 'newchamber' )
		{
			first = game.downloads.list.length;
			// a movie would play before the editor's menu
			await game.command( 'cm_play_intro_video 0' );
			for ( const [ x, y ] of [ [ 312, 407 ], [ 270, 287 ] ] )
				for ( const type of [ 'mouseMoved', 'mousePressed', 'mouseReleased' ] )
				{
					await game.send( 'Input.dispatchMouseEvent', { type, x, y, button: type === 'mouseMoved' ? 'none' : 'left', clickCount: type === 'mouseMoved' ? 0 : 1 } );
					await sleep( 1000 );
				}
		}
		if ( map !== 'menu' )
			await game.waitFor( /^Redownloading all lightmaps/, 240 );
		await sleep( 10000 );
		const pieces = new Set();
		for ( const { key, bytes } of game.downloads.list.slice( first ) )
		{
			const [ , file, index ] = key.match( /^\d+ \/content\/(.*)\.pieces\?v=.*&piece=(\d+)$/ ) ?? [];
			if ( file && !file.startsWith( 'ahead/' ) && bytes )
				pieces.add( `${ index * PIECE } ${ decodeURIComponent( file ) }` );
		}
		writeFileSync( path, [ ...pieces ].join( '\n' ) + '\n' );
		if ( map === 'menu' )
		{
			// there, a new resolution does not make the game save its list of shaders
			console.log( `menu: ${ pieces.size } pieces` );
			await game.close();
			continue;
		}
		// the game saves its list when the resolution changes
		await game.command( 'mat_setvideomode 1024 768 1' );
		await sleep( 5000 );
		const saved = await game.evaluate( `Module.FS.readFile( '/game/update/glshaders.cfg', { encoding: 'utf8' } )` );
		const known = existsSync( shaderList ) ? readFileSync( shaderList, 'utf8' ) : '';
		const shaders = new Set( [ ...entries( known ), ...entries( saved ) ] );
		writeFileSync( shaderList, `"glshadercache"\n{\n${ [ ...shaders ].map( ( entry, i ) => `\t"${ i }"\n\t${ entry }\n` ).join( '' ) }}\n` );
		console.log( `${ map }: ${ pieces.size } pieces, ${ shaders.size } pairs of shaders in all levels so far` );
	}
	catch ( error )
	{
		failed = 1;
		rmSync( path );
		console.log( `FAIL ${ map }: ${ error }` );
	}
	await game.close();
}
process.exit( failed );
