// Changes the polished display mode and render scale in the game's video settings with the keyboard. Keeps a picture of
// every step in PICTURES:
//   node tools/tests/browser/video.mjs [CONTENT] [MAP] [PICTURES]
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { pixels, root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/home' ), map, pictures ] = process.argv.slice( 2 );
const game = await start( content, { verbose: false, map } );
const codes = { Escape: 27, Enter: 13, ArrowUp: 38, ArrowDown: 40, ArrowRight: 39 };
let failed = 0, steps = 0;

function check( name, passed, detail = '' )
{
	failed += !passed;
	console.log( passed ? 'ok  ' : 'FAIL', name, detail );
}

async function look()
{
	if ( pictures )
		await game.screenshot( join( pictures, `video${ ++steps }.png` ) );
	return game.evaluate( `( { page: pagePixels(), picture, scale: Module.renderScale(), full: Module.isFullscreen() } )` );
}

async function press( ...keys )
{
	let state;
	for ( const key of keys )
	{
		for ( const type of [ 'keyDown', 'keyUp' ] )
		{
			await game.send( 'Input.dispatchKeyEvent', { type, key, code: key, windowsVirtualKeyCode: codes[key] } );
			await sleep( 100 );
		}
		await sleep( 1500 );
		state = await look();
	}
	return state;
}

const follows = ( { page, picture, scale } ) => page.every( ( size, i ) => Math.abs( size * scale / 100 - picture[i] ) <= 1 );

try
{
	if ( pictures )
		mkdirSync( pictures, { recursive: true } );
	await game.waitFor( /^Redownloading all lightmaps/, 600 );
	await sleep( 5000 );
	const before = await look();
	check( 'starts at the page\'s size', before.scale === 100 && !before.full && follows( before ), JSON.stringify( before ) );
	// pause menu, options, video
	await press( 'Escape', 'ArrowDown', 'ArrowDown', 'ArrowDown', 'Enter', 'ArrowDown', 'Enter' );
	const changed = await press( 'ArrowRight', 'ArrowRight', 'ArrowDown', 'ArrowRight' );
	check( 'the render scale changes the resolution', changed.scale < 100 && follows( changed ), JSON.stringify( changed ) );
	check( 'the display mode is the page\'s full screen', changed.full );
	await game.evaluate( 'document.exitFullscreen()' );
	await sleep( 1500 );
	const left = await look();
	check( 'the game notices that the browser left full screen', !left.full && follows( left ), JSON.stringify( left ) );
	await game.send( 'Emulation.setDeviceMetricsOverride', { width: 1000, height: 700, deviceScaleFactor: pixels, mobile: false } );
	await sleep( 2500 );
	check( 'the scale stays at another size', follows( await look() ) );
	const from = game.lines.length;
	await game.send( 'Page.reload' );
	await sleep( 1000 );
	await game.play();
	await game.waitFor( /^Redownloading all lightmaps/, 600, from );
	await sleep( 3000 );
	const again = await look();
	check( 'the scale lasts', again.scale === changed.scale && follows( again ), JSON.stringify( again ) );
	const error = game.lines.find( ( line ) => /^(EXCEPTION|Aborted|LOG )/.test( line ) );
	check( 'no errors', !error, error );
}
catch ( error )
{
	check( 'ran', false, `${ error.stack }\n${ game.lines.slice( -10 ).join( '\n' ) }` );
}
await game.close();
process.exit( failed ? 1 : 0 );
