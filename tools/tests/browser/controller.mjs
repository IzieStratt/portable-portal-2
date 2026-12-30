// Plays a retail level with a controller that the page pretends to have:
//   node tools/tests/browser/controller.mjs [CONTENT]
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/retail' ) ] = process.argv.slice( 2 );
const before = `
	const pad = { id: 'Test controller (STANDARD GAMEPAD)', index: 0, mapping: 'standard', connected: false, timestamp: 1, axes: [ 0, 0, 0, 0 ],
		buttons: Array.from( { length: 17 }, () => ( { pressed: false, touched: false, value: 0 } ) ) };
	navigator.getGamepads = () => [ pad.connected ? pad : null, null, null, null ];
	window.plug = ( connected ) => {
		pad.connected = connected;
		window.dispatchEvent( Object.assign( new Event( connected ? 'gamepadconnected' : 'gamepaddisconnected' ), { gamepad: pad } ) );
	};
	window.stick = ( axis, value ) => { pad.axes[axis] = value; pad.timestamp++; };
	window.press = ( button, pressed ) => { pad.buttons[button] = { pressed, touched: pressed, value: Number( pressed ) }; pad.timestamp++; };`;
const game = await start( content, { verbose: false, map: 'sp_a2_laser_stairs', before } );
let failed = 0;

function check( name, passed, detail = '' )
{
	failed += !passed;
	console.log( `${ passed ? 'ok  ' : 'FAIL' } ${ name } ${ detail }` );
}

// x, y, z, pitch, yaw
async function place()
{
	const from = game.lines.length;
	// the page drops a line that repeats the one before it
	await game.command( `echo ${ from }; getpos` );
	return ( await game.waitFor( /setang/, 10, from ) ).match( /-?\d+\.\d+/g ).map( Number );
}

async function moved( axis, value )
{
	const from = await place();
	await game.evaluate( `stick( ${ axis }, ${ value } )` );
	await sleep( 700 );
	await game.evaluate( `stick( ${ axis }, 0 )` );
	// only the second answer is surely from a frame that read the stick
	await place();
	await place();
	await sleep( 500 );
	const to = await place();
	return { distance: Math.hypot( to[0] - from[0], to[1] - from[1] ), turn: Math.abs( to[4] - from[4] ) };
}

try
{
	await game.waitFor( /^Redownloading all lightmaps/, 240 );
	await sleep( 8000 );
	check( 'nothing moves without a controller', ( await moved( 1, -1 ) ).distance < 1 );
	for ( const name of [ 'plugged in', 'plugged in again' ] )
	{
		await game.evaluate( 'plug( true )' );
		// the game looks for new controllers every 5 seconds
		await sleep( 6000 );
		// a real stick is never quite still, and sdl takes the first change it sees for the rest position
		for ( const value of [ 0.05, 0 ] )
		{
			await game.evaluate( `for ( const axis of [ 0, 1, 2, 3 ] ) stick( axis, ${ value } )` );
			await sleep( 300 );
			// the game reads the controller once a frame, and only the second answer is surely from a later one
			await place();
			await place();
		}
		const walk = await moved( 1, -1 ), look = await moved( 2, 1 );
		check( `${ name }: the left stick walks`, walk.distance > 20 && walk.turn < 1, `${ walk.distance.toFixed() } units` );
		check( `${ name }: the right stick turns`, look.turn > 5 && look.distance < 5, `${ look.turn.toFixed() } degrees, ${ look.distance.toFixed( 1 ) } units` );
		const { [2]: floor } = await place();
		const from = game.lines.length;
		await game.evaluate( 'press( 0, true )' );
		// the page shows answers once a second, which is longer than a jump, so this does not wait for each one
		for ( let i = 0; i < 10; i++ )
		{
			await game.command( 'getpos' );
			await sleep( 100 );
		}
		await place();
		await game.evaluate( 'press( 0, false )' );
		const air = Math.max( ...game.lines.slice( from ).filter( ( line ) => /setang/.test( line ) ).map( ( line ) => Number( line.match( /-?\d+\.\d+/g )[2] ) ) );
		check( `${ name }: A jumps`, air > floor + 5, `${ ( air - floor ).toFixed() } units` );
		await game.command( 'bind "Z AXIS POS" "echo left trigger"; bind "Z AXIS NEG" "echo right trigger"' );
		await sleep( 500 );
		for ( const [ button, side ] of [ [ 6, 'left' ], [ 7, 'right' ] ] )
		{
			const from = game.lines.length;
			await game.evaluate( `press( ${ button }, true )` );
			const seen = await game.waitFor( new RegExp( `^${ side } trigger` ), 3, from ).catch( () => '' );
			await game.evaluate( `press( ${ button }, false )` );
			await sleep( 300 );
			check( `${ name }: the ${ side } trigger works`, seen );
		}
		await sleep( 1500 );
		await game.evaluate( 'plug( false )' );
		await sleep( 1000 );
		check( `${ name }, then unplugged: nothing moves`, ( await moved( 1, -1 ) ).distance < 1 );
	}
	const errors = game.lines.filter( ( line ) => /^(EXCEPTION|Aborted)|haptic|rumble/i.test( line ) );
	check( 'no controller errors', !errors.length, `${ errors.length } lines, ${ errors[0] ?? '' }` );
}
catch ( error )
{
	check( 'the game kept running', false, `${ error }\n${ game.lines.slice( -8 ).join( '\n' ) }` );
}
await game.close();
process.exit( failed ? 1 : 0 );
