// Records what the page sends to the speakers and measures the tones of the home-made map. Nothing is heard:
//   node tools/tests/browser/sound.mjs [CONTENT]
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const RATE = 44100;
const [ content = join( root, 'build_browser/home' ) ] = process.argv.slice( 2 );

// adds a recorder beside whatever plays through the speakers
function record()
{
	window.recorded = [];
	const { connect } = AudioNode.prototype;
	AudioNode.prototype.connect = function( to, ...rest )
	{
		if ( to === this.context.destination )
		{
			const code = `registerProcessor( 'recorder', class extends AudioWorkletProcessor {
				process( [ [ left ] ] ) { left && this.port.postMessage( left ); return true; }
			} );`;
			this.context.audioWorklet.addModule( `data:text/javascript,${ encodeURIComponent( code ) }` ).then( () => {
				const recorder = new AudioWorkletNode( this.context, 'recorder', { numberOfOutputs: 0 } );
				recorder.port.onmessage = ( { data } ) => recorded.push( data );
				connect.call( this, recorder );
			} );
		}
		return connect.call( this, to, ...rest );
	};
}

const game = await start( content, { verbose: false, before: `( ${ record } )()` } );
const checks = [];
const check = ( name, passed, detail ) => checks.push( { name, passed, detail } );

async function hear( seconds )
{
	await game.evaluate( 'recorded.length = 0' );
	return async () => {
		await sleep( seconds * 1000 );
		const text = await game.evaluate( `( () => {
			const samples = recorded.flatMap( ( block ) => Array.from( block, ( value ) => Math.round( value * 32768 ) ) );
			const bytes = new Uint8Array( new Int16Array( samples ).buffer );
			let text = '';
			for ( const byte of bytes ) text += String.fromCharCode( byte );
			return btoa( text );
		} )()` );
		return new Int16Array( new Uint8Array( Buffer.from( text, 'base64' ) ).buffer );
	};
}

function measure( samples )
{
	const loud = ( value ) => Math.abs( value ) > 500;
	const tone = samples.slice( samples.findIndex( loud ), samples.findLastIndex( loud ) + 1 );
	let rises = 0, jump = 0, peak = 0;
	for ( let i = 1; i < tone.length; i++ )
	{
		rises += tone[i - 1] < 0 && tone[i] >= 0;
		jump = Math.max( jump, Math.abs( tone[i] - tone[i - 1] ) );
		peak = Math.max( peak, Math.abs( tone[i] ) );
	}
	return { seconds: tone.length / RATE, pitch: rises / ( tone.length / RATE ), peak, jump };
}

try
{
	await game.waitFor( /^STATS/ );
	await sleep( 3000 );
	await game.command( 'volume 1; play e2e/tone.wav' );
	await sleep( 2500 );
	for ( const type of [ 'mousePressed', 'mouseReleased' ] )
		await game.send( 'Input.dispatchMouseEvent', { type, x: 640, y: 400, button: 'left', clickCount: 1 } );
	const clicked = Date.now();
	while ( Date.now() < clicked + 10000 && !await game.evaluate( 'recorded.length' ) )
		await sleep( 50 );
	check( 'a click starts the sound', await game.evaluate( 'recorded.length > 0' ), `after ${ Date.now() - clicked } ms` );
	const missed = await ( await hear( 1 ) )();
	check( 'a sound from before the click does not play late', missed.every( ( value ) => Math.abs( value ) < 500 ) );

	for ( const [ name, hertz ] of [ [ 'tone.wav', 440 ], [ 'song.mp3', 550 ], [ 'speech.wav', 660 ] ] )
	{
		const heard = await hear( 3 );
		await game.command( `play e2e/${ name }` );
		const { seconds, pitch, peak, jump } = measure( await heard() );
		// a hole or a repeated piece shows as a step that a sine of this pitch does not have
		const steepest = peak * 2 * Math.PI * hertz / RATE;
		check( `${ name } plays clean, in time and in tune`,
			Math.abs( seconds - 1 ) < 0.1 && Math.abs( pitch - hertz ) < 5 && jump < steepest * 1.3,
			`${ seconds.toFixed( 2 ) } s, ${ pitch.toFixed() } Hz, peak ${ peak }, largest step ${ jump } of ${ steepest.toFixed() }` );
	}

	const heard = await hear( 3 );
	await game.command( 'play e2e/tone.wav' );
	await sleep( 300 );
	const from = game.lines.length;
	await game.command( 'host_sleep 600' );
	await game.waitFor( /^SLOW/, 5, from );
	await game.command( 'host_sleep 0' );
	const samples = await heard();
	const { peak, jump } = measure( samples );
	const heardAt = Array.from( samples.keys() ).filter( ( i ) => Math.abs( samples[i] ) > 20 );
	const played = heardAt.length / RATE;
	const silence = Math.max( ...heardAt.slice( 1 ).map( ( at, i ) => at - heardAt[i] ) ) / RATE;
	check( 'a frame of 600 ms leaves a silence, without a click or a repeat', silence > 0.2 && played < 1.02 && jump < peak * 2 * Math.PI * 440 / RATE * 1.3,
		`${ silence.toFixed( 2 ) } s silent, ${ played.toFixed( 2 ) } of 1.00 s played, peak ${ peak }, largest step ${ jump }` );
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
