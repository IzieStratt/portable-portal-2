// Changes the size of the page and the game's resolution, and checks where the picture ends up. The rules for a polished
// build differ, see browser/README.md:
//   node tools/tests/browser/resize.mjs [CONTENT] [FOLDER FOR PICTURES] [SCALE] [MAP]
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/home' ), pictures, scale = 1, map ] = process.argv.slice( 2 );
const game = await start( content, { verbose: false, map, scale: Number( scale ) } );
let failed = 0, polished;

function check( name, passed, detail = '' )
{
	failed += !passed;
	console.log( `${ passed ? 'ok  ' : 'FAIL' } ${ name } ${ detail }` );
}

const resize = ( width, height ) => game.send( 'Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: Number( scale ), mobile: false } );

// in screen pixels. frame is the size of the last frame that reached the page, and pixel how large the page shows one of its pixels
const look = () => game.evaluate( `( () => {
	const { left, top, width, height } = canvas.getBoundingClientRect();
	const [ x, y, w, h ] = [ left, top, width, height ].map( ( size ) => Math.round( size * devicePixelRatio ) );
	const { transform, objectFit } = getComputedStyle( canvas );
	const pixel = objectFit === 'none' && new DOMMatrix( transform ).a * devicePixelRatio;
	return { page: pagePixels(), picture, frame: [ canvas.width, canvas.height ], x, y, w, h, pixel };
} )()` );

async function expect( name, resolution )
{
	await sleep( 2500 );
	const { page, picture, frame, x, y, w, h } = await look();
	const wanted = resolution ?? page;
	const shrink = Math.min( 1, page[0] / wanted[0], page[1] / wanted[1] );
	const shown = polished ? page : wanted.map( ( size ) => size * shrink );
	const near = ( a, b ) => Math.abs( a - b ) <= 1;
	check( name, `${ picture }` === `${ wanted }` && `${ frame }` === `${ wanted }`
		&& near( w, shown[0] ) && near( h, shown[1] ) && near( x, ( page[0] - w ) / 2 ) && near( y, ( page[1] - h ) / 2 ),
		`page ${ page.join( 'x' ) }, game ${ picture.join( 'x' ) }, frame ${ frame.join( 'x' ) }, shown ${ w }x${ h } at ${ x },${ y }` );
	if ( pictures )
		await game.screenshot( join( pictures, `${ name.replaceAll( ' ', '-' ) }.png` ) );
}

const stats = () => game.lines.findLast( ( line ) => line.startsWith( 'STATS' ) );
async function textures()
{
	await game.waitFor( /^STATS/, 30, game.lines.length );
	return Number( stats().match( /textures (\d+) MB/ )[1] );
}

async function yaw()
{
	const from = game.lines.length;
	await game.command( 'getpos' );
	return Number( ( await game.waitFor( /setang/, 10, from ) ).split( 'setang' )[1].match( /-?\d+\.\d+/g )[1] );
}

// how far the view turns when the mouse moves 200 page pixels
async function turn()
{
	await game.send( 'Input.dispatchMouseEvent', { type: 'mouseMoved', x: 600, y: 360 } );
	await sleep( 500 );
	const from = await yaw();
	for ( let x = 610; x <= 800; x += 10 )
		await game.send( 'Input.dispatchMouseEvent', { type: 'mouseMoved', x, y: 360 } );
	await sleep( 500 );
	return ( from - await yaw() + 360 ) % 360;
}

try
{
	// a retail build plays the startup movie first
	await game.waitFor( /^Redownloading all lightmaps/, 240 );
	await sleep( 6000 );
	// the first turn after loading can miss a step
	await turn();
	const turned = await turn();
	polished = await game.evaluate( `!!Module._Page_Resize` );
	const kind = polished ? 'polished' : 'retail';
	const first = ( await look() ).page;
	const kept = polished ? undefined : first;
	await expect( `${ kind } start`, first );
	await game.memory( 'before' );
	for ( const [ name, width, height ] of [ [ 'smaller', 900, 500 ], [ 'narrow', 500, 700 ], [ 'odd', 1001, 601 ], [ 'larger', 1500, 900 ], [ 'tiny', 320, 200 ] ] )
	{
		await resize( width, height );
		// the game's picture is at least 256 pixels high
		await expect( `${ kind } ${ name }`, kept ?? ( name === 'tiny' ? ( await look() ).page.map( ( size, i, page ) => Math.round( size * Math.max( 1, 256 / page[1] ) ) ) : undefined ) );
	}
	// a window that is being dragged, from a size that is shown pixel for pixel
	await resize( 700, 720 );
	await sleep( 2500 );
	let ownSize = true;
	for ( let width = 700; width <= 1280; width += 20 )
	{
		await resize( width, 720 );
		await sleep( 30 );
		if ( polished )
		{
			const { x, y, pixel } = await look();
			ownSize &&= Math.abs( pixel - 1 ) < 0.001 && !x && !y;
		}
	}
	check( `${ kind } never scales the picture during a drag`, ownSize );
	await expect( `${ kind } dragged`, kept );
	// the first change can add a buffer that the game had not needed yet
	const before = await textures();
	for ( const width of [ 900, 1000, 1100, 1280 ] )
	{
		await resize( width, 720 );
		await sleep( 1500 );
	}
	const after = await textures();
	check( `${ kind } keeps no textures of old sizes`, after <= before + 2, `${ before } MB before, ${ after } MB after` );
	await game.memory( 'after' );
	if ( polished )
	{
		await game.evaluate( 'Module.setRenderScale( 50 )' );
		await expect( 'polished half scale', ( await look() ).page.map( ( size ) => Math.round( size / 2 ) ) );
	}
	else
	{
		await game.command( 'mat_setvideomode 800 600 1' );
		await expect( 'retail picked 800x600', [ 800, 600 ] );
	}
	const turnedNow = await turn();
	check( `${ kind } turns as far at another resolution`, turned > 5 && Math.abs( turned - turnedNow ) < 1, `${ turned.toFixed( 1 ) } and ${ turnedNow.toFixed( 1 ) } degrees` );
	console.log( stats() );
}
catch ( error )
{
	check( 'the game kept running', false, `${ error }\n${ game.lines.slice( -8 ).join( '\n' ) }` );
}
const errors = game.lines.filter( ( line ) => /^(EXCEPTION|Aborted|webgl: a program|LOG )/.test( line ) );
check( 'no drawing errors', !errors.length, errors[0]?.slice( 0, 300 ) );
await game.close();
process.exit( failed ? 1 : 0 );
