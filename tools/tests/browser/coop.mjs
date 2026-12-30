// Two tabs play mp_coop_doors together. Each has to draw what the other one does, also while the host's tab is hidden:
//   node tools/tests/browser/coop.mjs [CONTENT] [PICTURES]
// Instead of CONTENT it takes the link that tools/tests/website/site.mjs --serve prints. Then two browsers with separate profiles
// play through the website's relay, and every message takes 50 ms longer. the host starts in the game's menu, and the guest opens
// the link that it copies. they meet in mp_coop_start and then change to mp_coop_doors
import { join } from 'node:path';
import { writeFileSync } from 'node:fs';
import { open, pixels, root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/retail' ), pictures ] = process.argv.slice( 2 );
const online = content.startsWith( 'http' );
const host = online ? await visit( '/' ) : await start( content, { verbose: false, room: 'test', map: 'mp_coop_doors' } );
let failed = 0;

function check( name, passed, detail = '' )
{
	failed += !passed;
	console.log( `${ passed ? 'ok  ' : 'FAIL' } ${ name } ${ detail }` );
}

async function visit( address )
{
	const tab = await open( content, { onLine() {}, before: `const send = WebSocket.prototype.send;
		WebSocket.prototype.send = function( data ) { setTimeout( () => this.readyState === 1 && send.call( this, data ), 50 ); };
		navigator.clipboard.writeText = async ( text ) => { window.copied = text; };` } );
	// the link leads to the game's page once the browser has the key
	while ( !await tab.evaluate( `typeof runCommand === 'function'` ).catch( () => {} ) )
		await sleep( 100 );
	await tab.send( 'Page.navigate', { url: new URL( address, content ).href } );
	return tab;
}

// the same browser's second window. the page keeps its own list of lines
async function openGuest()
{
	const { targetId } = await host.send( 'Target.createTarget', { url: 'about:blank', newWindow: true }, '' );
	const { sessionId } = await host.send( 'Target.attachToTarget', { targetId, flatten: true }, '' );
	const send = ( method, params ) => host.send( method, params, sessionId );
	await send( 'Runtime.disable' );
	await send( 'Emulation.setDeviceMetricsOverride', { width: 1280, height: 720, deviceScaleFactor: pixels, mobile: false } );
	await send( 'Page.navigate', { url: `http://127.0.0.1:${ host.port }/?room=test` } );
	return { send, async evaluate( expression )
	{
		const { result, exceptionDetails } = await send( 'Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true } );
		if ( exceptionDetails )
			throw new Error( exceptionDetails.exception?.description ?? exceptionDetails.text );
		return result.value;
	} };
}

const command = ( tab, text ) => tab.evaluate( `runCommand( ${ JSON.stringify( text ) } )` );

async function waitFor( tab, pattern, seconds, from = 0 )
{
	for ( const end = Date.now() + seconds * 1000; Date.now() < end; await sleep( 200 ) )
	{
		const found = await tab.evaluate( `lines.slice( ${ from } ).find( ( line ) => ${ pattern }.test( line ) )` ).catch( () => {} );
		if ( found )
			return found;
	}
	throw new Error( `no line matched ${ pattern }: ${ await tab.evaluate( `lines.slice( -8 ).join( '\\n' )` ) }` );
}

async function click( tab, x = 640, y = 360 )
{
	for ( const type of [ 'mouseMoved', 'mousePressed', 'mouseReleased' ] )
	{
		await tab.send( 'Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 } );
		await sleep( 600 );
	}
}

// the page keeps the click that gives the game the mouse
async function takeMouse( tab )
{
	for ( let i = 0; i < 5 && !await tab.evaluate( 'captured()' ); i++ )
		await click( tab );
}

const players = [ 'null', 'Entities.FindByClassname( null, "player" )' ].map( ( last ) => `Entities.FindByClassname( ${ last }, "player" )` );

// where the server has a player
async function place( player )
{
	const from = await host.evaluate( 'lines.length' );
	await command( host, `script printl( "${ from } at " + ${ players[player] }.GetOrigin() )` );
	return ( await waitFor( host, new RegExp( `^${ from } at ` ), 20, from ) ).split( ' at ' )[1].match( /-?\d+(\.\d+)?/g ).map( Number );
}

const distance = ( a, b ) => Math.hypot( a[0] - b[0], a[1] - b[1] );

// the spot has to be free, because the game pushes players apart who stand in each other
async function put( player, tab, x, y, yaw )
{
	await command( host, `script ${ players[player] }.SetOrigin( Vector( ${ x }, ${ y }, 8 ) )` );
	await sleep( 1000 );
	await command( tab, `setang 0 ${ yaw } 0` );
	await sleep( 4000 );
	const there = await place( player );
	if ( distance( there, [ x, y ] ) > 1 )
		throw new Error( `player ${ player } stands at ${ there }, not at ${ x } ${ y }` );
}

// holds a key until its player has gone far enough. a slow picture also slows the game's time
async function walk( tab, letter, player )
{
	const send = ( type ) => tab.send( 'Input.dispatchKeyEvent', { type, code: `Key${ letter }`, key: letter.toLowerCase(), windowsVirtualKeyCode: letter.charCodeAt() } );
	const from = await place( player );
	await send( 'keyDown' );
	for ( const end = Date.now() + 25000; Date.now() < end && distance( from, await place( player ) ) < 50; )
		await sleep( 200 );
	await send( 'keyUp' );
	await sleep( 2000 );
	return distance( from, await place( player ) );
}

let shots = 0;
// the page's picture as rgba bytes
async function picture( tab, name )
{
	const { data } = await tab.send( 'Page.captureScreenshot', { format: 'png' } );
	if ( pictures )
		writeFileSync( join( pictures, `${ ++shots }-${ name }.png` ), Buffer.from( data, 'base64' ) );
	return Buffer.from( await tab.evaluate( `( async () => {
		const image = await createImageBitmap( await ( await fetch( 'data:image/png;base64,${ data }' ) ).blob() );
		const drawing = new OffscreenCanvas( image.width, image.height ).getContext( '2d' );
		drawing.drawImage( image, 0, 0 );
		const bytes = drawing.getImageData( 0, 0, image.width, image.height ).data;
		let text = '';
		for ( let i = 0; i < bytes.length; i += 4096 )
			text += String.fromCharCode( ...bytes.subarray( i, i + 4096 ) );
		return btoa( text );
	} )()` ), 'base64' );
}

// the share of the picture, in percent, that passes
function share( image, test )
{
	let found = 0;
	for ( let i = 0; i < image.length; i += 4 )
		found += test( i, image[i], image[i + 1], image[i + 2] );
	return found / image.length * 400;
}
// how much of the picture's width, in percent, the changes between two pictures span. a robot that stands still waves its arms
function span( a, b )
{
	const width = 1280 * pixels, columns = new Array( width ).fill( 0 );
	for ( let i = 0; i < a.length; i += 4 )
		columns[i / 4 % width] += Math.abs( a[i] - b[i] ) + Math.abs( a[i + 1] - b[i + 1] ) + Math.abs( a[i + 2] - b[i + 2] ) > 60;
	const hit = columns.flatMap( ( count, column ) => count > 3 ? [ column ] : [] );
	return hit.length ? ( hit.at( -1 ) - hit[0] + 1 ) / width * 100 : 0;
}
// waits until nothing but idle arms moves. the first pictures of a room lack what is still loading, and a slow game draws late
async function settled( tab, name )
{
	let image = await picture( tab, name ), calm = 100;
	for ( let i = 0; i < 10 && calm > 25; i++ )
	{
		await sleep( 3000 );
		const next = await picture( tab, name );
		calm = span( image, next );
		image = next;
	}
	return { image, calm };
}

const isBlue = ( _, red, green, blue ) => blue > 150 && blue > red + 80;
const isOrange = ( _, red, green, blue ) => red > 150 && red > blue + 80;

let guest;
try
{
	if ( online )
	{
		await waitFor( host, /^Did not detect any valid joysticks/, 60 );
		// the start screen comes before the menu
		await sleep( 15000 );
		await click( host );
		await sleep( 2000 );
		// play cooperative game, then standard co-op
		for ( const y of [ 362, 513 ] )
		{
			await click( host, 250, y );
			await sleep( 3000 );
		}
		const link = await host.evaluate( 'window.copied' );
		check( 'the menu copies a link without the key', /\/\?room=\w+$/.test( link ), link );
		guest = await visit( link );
	}
	else
		guest = await openGuest();
	await sleep( 4000 );
	await click( guest );
	// drawing in software, the guest's page can take longer to load again than the host waits. this counts from the next join
	await waitFor( host, /^Did not detect any valid joysticks/, 120 );
	await command( host, 'sv_timeout 300' );
	await waitFor( guest, /^Redownloading all lightmaps/, 400 );
	if ( online )
	{
		const from = await guest.evaluate( 'lines.length' );
		await command( host, 'changelevel mp_coop_doors' );
		await waitFor( guest, /^Redownloading all lightmaps/, 400, from );
	}
	await sleep( 15000 );
	await command( host, 'sv_cheats 1' );
	await sleep( 2000 );
	for ( const tab of [ host, guest ] )
	{
		await command( tab, 'mat_fullbright 1; cl_drawhud 0; crosshair 0; r_drawviewmodel 0' );
		await takeMouse( tab );
	}

	for ( const [ walker, watcher, who, other ] of [ [ host, guest, 'host', 'guest' ], [ guest, host, 'guest', 'host' ] ] )
	{
		const number = walker === host ? 0 : 1;
		await put( number, walker, -9620, -860, 90 );
		await put( 1 - number, watcher, -9593, -1000, 90 );
		const before = await settled( watcher, `${ other }-before-walk` );
		const rest = await place( 1 - number ), walked = await walk( walker, 'D', number );
		check( `a key in the ${ who }'s tab moves only the ${ who }`, walked >= 50 && distance( rest, await place( 1 - number ) ) < 1, `${ walked.toFixed() } units` );
		const after = await settled( watcher, `${ other }-sees-walk` );
		const moved = span( before.image, after.image ), calm = Math.max( before.calm, after.calm );
		check( `the ${ other }'s tab draws it`, moved > calm + 10, `across ${ moved.toFixed() }% of the picture, ${ calm.toFixed() }% without a walk` );
	}

	// each shoots at a white wall of its own, because portals of two players cannot overlap
	for ( const [ shooter, watcher, y, pitch, yaw, isColor, color, who, other ] of [
		[ host, guest, -900, 0, 14, isBlue, 'blue', 'host', 'guest' ], [ guest, host, -800, -40, 85, isOrange, 'orange', 'guest', 'host' ] ] )
	{
		const number = shooter === host ? 0 : 1;
		await put( 1 - number, watcher, -9650, y, yaw );
		await put( number, shooter, -9593, -1000, yaw );
		for ( const tab of [ shooter, watcher ] )
			await command( tab, `setang ${ pitch } ${ yaw } 0` );
		await sleep( 3000 );
		await takeMouse( shooter );
		const none = share( await picture( watcher, `${ other }-before-portal` ), isColor );
		let portal = 0;
		// at one or two frames a second the game can miss a click
		for ( let i = 0; i < 4 && portal <= none + 0.1; i++ )
		{
			await click( shooter );
			await sleep( 8000 );
			portal = share( await picture( watcher, `${ other }-sees-portal` ), isColor );
		}
		check( `the ${ other }'s tab draws the ${ who }'s ${ color } portal`, portal > none + 0.1, `${ none.toFixed( 2 ) }% to ${ portal.toFixed( 2 ) }% of the picture` );
	}

	// both tabs share one software renderer, and the host's picture would leave the loading guest too little of it
	await command( host, 'mat_norendering 1' );
	const from = await host.evaluate( 'lines.length' ), reloaded = Date.now();
	await guest.send( 'Page.reload' );
	await sleep( 4000 );
	await click( guest );
	await waitFor( guest, /^Redownloading all lightmaps/, 240 );
	await sleep( 15000 );
	const starts = await host.evaluate( `lines.slice( ${ from } ).filter( ( line ) => /^Host_NewGame on map/.test( line ) ).length` );
	check( 'the guest is back after loading the page again', starts === 1, `in ${ ( ( Date.now() - reloaded ) / 1000 ).toFixed() } s` );
	await command( host, 'sv_cheats 1; mat_norendering 0' );
	await sleep( 2000 );
	await put( 0, host, -9620, -860, 90 );
	await put( 1, guest, -9593, -1000, 90 );

	const { targetInfos } = await host.send( 'Target.getTargets', {}, '' );
	const { targetId } = targetInfos.find( ( { type, url } ) => type === 'page' && ( online || url.includes( 'map=' ) ) );
	const { windowId } = await host.send( 'Browser.getWindowForTarget', { targetId }, '' );
	await host.send( 'Browser.setWindowBounds', { windowId, bounds: { windowState: 'minimized' } }, '' );
	await sleep( 3000 );
	const walked = await walk( guest, 'W', 1 );
	check( 'the guest walks while the host\'s tab is hidden', walked >= 50 && await host.evaluate( 'document.hidden' ), `${ walked.toFixed() } units` );
	const errors = ( await Promise.all( [ host, guest ].map( ( tab ) => tab.evaluate( 'lines' ) ) ) ).flat().filter( ( line ) => /^(EXCEPTION|Aborted|Host_Error)/.test( line ) );
	check( 'no errors', !errors.length, errors[0] );
}
catch ( error )
{
	check( 'the game kept running', false, error );
}
await host.close();
if ( online )
	await guest?.close();
process.exit( failed ? 1 : 0 );
