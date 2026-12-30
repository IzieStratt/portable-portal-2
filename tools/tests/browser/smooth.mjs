// Plays a minute of sp_a2_laser_stairs and lists every frame that anyone would notice, with what the game waited for:
//   node tools/tests/browser/smooth.mjs [CONTENT] [VISITS]
import { mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/retail' ), visits = 2 ] = process.argv.slice( 2 );
const LONGEST = 250;
// the second visit finds the files and shaders of the first
const profile = mkdtempSync( join( root, 'build_browser/profile-' ) );
let failed = 0, port;
for ( let visit = 1; visit <= visits; visit++ )
{
	const game = await start( content, { verbose: false, map: 'sp_a2_laser_stairs', width: 1280, height: 800, scale: 2, profile, port } );
	port = game.port;
	const key = ( type, name, code, number ) => game.send( 'Input.dispatchKeyEvent', { type, key: name, code, windowsVirtualKeyCode: number, text: type === 'keyDown' ? name : undefined } );
	let x = 640;
	async function look( ms, step = 6 )
	{
		for ( const end = Date.now() + ms; Date.now() < end; await sleep( 16 ) )
			await game.send( 'Input.dispatchMouseEvent', { type: 'mouseMoved', x: x = ( x + step ) % 1200, y: 400 } );
	}
	async function hold( name, code, number, ms, step )
	{
		await key( 'keyDown', name, code, number );
		await look( ms, step );
		await key( 'keyUp', name, code, number );
	}
	async function fire( button )
	{
		for ( const type of [ 'mousePressed', 'mouseReleased' ] )
			await game.send( 'Input.dispatchMouseEvent', { type, x, y: 400, button, clickCount: 1 } );
		await sleep( 1500 );
	}
	try
	{
		await game.waitFor( /^Redownloading all lightmaps/, 240 );
		const from = game.lines.length;
		const parts = {
			start: () => sleep( 6000 ),
			forward: () => hold( 'w', 'KeyW', 87, 8000, 0 ),
			look: () => look( 5000 ),
			async room() { await game.command( 'sv_cheats 1; god; setpos 0 -150 -30' ); await look( 6000 ); },
			async portals()
			{
				await game.command( 'setang 0 270 0' );
				await sleep( 500 );
				await fire( 'left' );
				await game.command( 'setang -2 11 0' );
				await sleep( 300 );
				await fire( 'right' );
				await game.command( 'setang 0 -40 0' );
				await sleep( 2000 );
			},
			async walk()
			{
				await game.command( 'setpos 0 -330 -30; setang 0 270 0' );
				for ( let i = 0; i < 4; i++ )
				{
					await hold( 'w', 'KeyW', 87, 2000 );
					await hold( 'a', 'KeyA', 65, 1000 );
					await hold( 's', 'KeyS', 83, 1500 );
				}
			},
			still: () => sleep( 15000 ),
		};
		for ( const [ name, play ] of Object.entries( parts ) )
		{
			await game.command( `echo PART ${ name }` );
			await play();
		}
		const lines = game.lines.slice( from ), slow = lines.filter( ( line ) => line.startsWith( 'SLOW' ) );
		const lengths = slow.map( ( line ) => Number( line.match( /\d+/ )[0] ) );
		const longest = Math.max( 0, ...lengths ), errors = game.lines.filter( ( line ) => /^(EXCEPTION|Aborted|webgl: a program|LOG )/.test( line ) );
		const passed = longest < LONGEST && !errors.length;
		failed += !passed;
		console.log( `${ passed ? 'ok  ' : 'FAIL' } visit ${ visit }: ${ slow.length } frames over 50 ms, the longest ${ longest } ms, ${ lengths.reduce( ( sum, ms ) => sum + ms, 0 ) } ms together. ${ errors.length } errors ${ errors[0] ?? '' }` );
		console.log( lines.filter( ( line ) => /^(SLOW|PART)/.test( line ) ).join( '\n' ) );
	}
	catch ( error )
	{
		failed++;
		console.log( `FAIL ${ error }\n${ game.lines.slice( -8 ).join( '\n' ) }` );
	}
	await game.close();
}
rmSync( profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 } );
process.exit( failed ? 1 : 0 );
