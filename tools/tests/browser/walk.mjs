// Opens the home-made map, walks and looks around with real key and mouse events, opens a menu, and reloads the page:
//   node tools/tests/browser/walk.mjs [CONTENT] [PICTURE]
import { join } from 'node:path';
import { pixels, root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/home' ), picture ] = process.argv.slice( 2 );
// a sharp screen, where the mac version turns twice as far for the same movement
const SCALE = 2;
const game = await start( content, { verbose: false, scale: SCALE } );
const checks = [];
const check = ( name, passed, detail ) => checks.push( { name, passed, detail } );

async function where()
{
	const from = game.lines.length;
	await game.command( 'getpos' );
	const line = await game.waitFor( /setpos.*setang/, 10, from );
	const [ x, y, z, pitch, yaw ] = line.match( /-?\d+\.\d+/g ).map( Number );
	return { x, y, z, pitch, yaw };
}

async function hold( key, code, windowsVirtualKeyCode, ms )
{
	await game.send( 'Input.dispatchKeyEvent', { type: 'keyDown', key, code, windowsVirtualKeyCode, text: key.length === 1 ? key : undefined } );
	await sleep( ms );
	await game.send( 'Input.dispatchKeyEvent', { type: 'keyUp', key, code, windowsVirtualKeyCode } );
	await sleep( 300 );
}

const captured = () => game.evaluate( 'document.pointerLockElement === canvas' );
async function click()
{
	for ( const type of [ 'mousePressed', 'mouseReleased' ] )
		await mouse( type, 640, 400, { button: 'left', clickCount: 1 } );
	await sleep( 1000 );
}

const mouse = ( type, x, y, extra = {} ) => game.send( 'Input.dispatchMouseEvent', { type, x, y, ...extra } );
const degrees = ( from, to ) => ( to - from + 540 ) % 360 - 180;
const distance = ( a, b ) => Math.hypot( b.x - a.x, b.y - a.y );

try
{
	await game.waitFor( /^STATS/ );
	await sleep( 3000 );
	check( 'the click before the game captures the mouse', await captured() );

	const first = await where();
	await hold( 'w', 'KeyW', 87, 1000 );
	const forward = await where();
	const heading = Math.atan2( forward.y - first.y, forward.x - first.x ) * 180 / Math.PI;
	check( 'W walks forward', distance( first, forward ) > 60 && Math.abs( degrees( first.yaw, heading ) ) < 5, `${ distance( first, forward ).toFixed() } units` );
	await hold( 's', 'KeyS', 83, 1000 );
	const back = await where();
	check( 'S walks back', distance( forward, back ) > 60 && distance( first, back ) < distance( first, forward ), `${ distance( forward, back ).toFixed() } units` );

	for ( let i = 1; i <= 20; i++ )
		await mouse( 'mouseMoved', 640 + i * 10, 400 + i * 3 );
	await sleep( 500 );
	const turned = await where();
	// m_yaw is 0.022 and the sensitivity 3
	check( 'the mouse turns right as far as on a mac', Math.abs( degrees( back.yaw, turned.yaw ) + 200 * SCALE * pixels * 0.066 ) < 0.5, `${ degrees( back.yaw, turned.yaw ).toFixed( 1 ) } degrees` );
	check( 'the mouse looks down', turned.pitch > back.pitch + 0.5, `${ ( turned.pitch - back.pitch ).toFixed( 1 ) } degrees` );

	await game.send( 'Input.dispatchKeyEvent', { type: 'keyDown', key: ' ', code: 'Space', windowsVirtualKeyCode: 32 } );
	await sleep( 200 );
	const jumping = await where();
	await game.send( 'Input.dispatchKeyEvent', { type: 'keyUp', key: ' ', code: 'Space', windowsVirtualKeyCode: 32 } );
	check( 'Space jumps', jumping.z > turned.z + 5, `${ ( jumping.z - turned.z ).toFixed() } units up` );
	await sleep( 1000 );

	await game.command( 'gameui_activate' );
	await sleep( 1500 );
	check( 'a menu frees the mouse', !await captured() );
	// the middle of the pause menu has no button
	await click();
	check( 'a click in a menu does not capture it', !await captured() );
	await game.command( 'gameui_hide' );
	await sleep( 1500 );
	check( 'the game captures it again after the menu', await captured() );

	// what the page sees of esc in a normal window: the browser frees the mouse and keeps the key
	const wanted = () => game.evaluate( 'captureWanted' );
	await game.evaluate( 'document.exitPointerLock()' );
	await sleep( 1500 );
	check( 'losing the mouse opens the pause menu', !await wanted() );
	await hold( 'Escape', 'Escape', 27, 100 );
	await sleep( 1200 );
	check( 'Esc closes the menu', await wanted() );
	await hold( 'w', 'KeyW', 87, 100 );
	await sleep( 1500 );
	check( 'the next key takes the mouse', await captured() );
	await game.evaluate( 'document.exitPointerLock()' );
	await sleep( 1500 );
	await hold( 'Escape', 'Escape', 27, 100 );
	await sleep( 1200 );
	await click();
	check( 'the next click takes the mouse', await captured() );

	const errors = game.lines.filter( ( line ) => /^(EXCEPTION|Aborted|webgl: a program|LOG .*(WebGL|GL_))/.test( line ) );
	check( 'no drawing errors', !errors.length, errors[0]?.slice( 0, 300 ) );
	if ( picture )
		await game.screenshot( picture );
	console.log( game.lines.filter( ( line ) => line.startsWith( 'STATS' ) ).at( -1 ) );

	await game.command( 'con_logfile puzzles/kept.txt; echo written before the reload' );
	await sleep( 2000 );
	const reloaded = game.lines.length;
	await game.send( 'Page.reload' );
	await sleep( 1000 );
	await game.play();
	await game.waitFor( /^STATS/, 120, reloaded );
	const kept = await game.evaluate( `Module.FS.readFile( '/game/portal2/puzzles/kept.txt', { encoding: 'utf8' } )` );
	check( 'a file in puzzles survives a reload', kept.includes( 'written before the reload' ) );
}
catch ( error )
{
	check( 'the game kept running', false, `${ error }` );
	console.log( game.lines.slice( -8 ).join( '\n' ) );
}
await game.close();
for ( const { name, passed, detail } of checks )
	console.log( `${ passed ? 'ok  ' : 'FAIL' } ${ name }${ detail ? `: ${ detail }` : '' }` );
process.exit( checks.every( ( { passed } ) => passed ) ? 0 : 1 );
