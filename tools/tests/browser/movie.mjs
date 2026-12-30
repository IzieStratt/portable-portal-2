// Plays a retail movie full-screen and compares when its picture and its sound change with the file's own:
//   node tools/tests/browser/movie.mjs [CONTENT]
import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/retail' ) ] = process.argv.slice( 2 );
const SECONDS = 40, STEP = 0.02, RATE = 44100, PIXELS = 16 * 9;
const steps = Math.floor( SECONDS / STEP );
const loudness = ( energy, samples ) => Math.log( 30 + 32768 * Math.sqrt( energy / ( samples || 1 ) ) );

const decode = ( ...args ) => execFileSync( 'ffmpeg', [ '-v', 'error', '-t', SECONDS, '-i', join( content, 'portal2/media/attract_turrets.bik' ), ...args, '-' ],
	{ maxBuffer: 1 << 30 } );
const picture = decode( '-an', '-vf', `fps=${ 1 / STEP },scale=16:9:flags=area,format=gray`, '-f', 'rawvideo' );
const light = Array.from( { length: steps }, ( _, i ) => picture.subarray( i * PIXELS, ( i + 1 ) * PIXELS ).reduce( ( sum, value ) => sum + value, 0 ) / PIXELS );
const sound = decode( '-map', '0:a:0', '-ac', 1, '-ar', RATE, '-f', 'f32le' ), block = RATE * STEP;
const loud = Array.from( { length: steps }, ( _, i ) => {
	let energy = 0;
	for ( let k = i * block; k < ( i + 1 ) * block; k++ )
		energy += sound.readFloatLE( k * 4 ) ** 2;
	return loudness( energy, block );
} );

// notes the brightness of each frame and the energy of each block of sound, with their times
function record()
{
	window.heard = [];
	window.seen = [];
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
				recorder.port.onmessage = ( { data } ) => heard.push( [ performance.now(), data.reduce( ( sum, value ) => sum + value * value, 0 ), data.length ] );
				connect.call( this, recorder );
			} );
		}
		return connect.call( this, to, ...rest );
	};
	const small = new OffscreenCanvas( 16, 9 ).getContext( '2d', { willReadFrequently: true } );
	requestAnimationFrame( function look()
	{
		const canvas = document.querySelector( 'canvas' );
		if ( canvas?.width )
		{
			small.drawImage( canvas, 0, 0, 16, 9 );
			const { data } = small.getImageData( 0, 0, 16, 9 );
			let sum = 0;
			for ( let i = 0; i < data.length; i += 4 )
				sum += 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
			seen.push( [ performance.now(), sum / ( data.length / 4 ) ] );
		}
		requestAnimationFrame( look );
	} );
}

// how well two courses match, and how much later than in the file the part from FROM to TO comes
function match( mine, theirs, from, to )
{
	const centered = ( values ) => {
		const mean = values.reduce( ( sum, value ) => sum + value, 0 ) / values.length;
		return values.map( ( value ) => value - mean );
	};
	const product = ( a, b ) => a.reduce( ( sum, value, i ) => sum + value * b[i], 0 );
	const wanted = centered( theirs.slice( from, to ) );
	let best = { likeness: -1 };
	for ( let first = 0; first + to - from <= mine.length; first++ )
	{
		const found = centered( mine.slice( first, first + to - from ) );
		const likeness = product( found, wanted ) / Math.sqrt( product( found, found ) * product( wanted, wanted ) || 1 );
		if ( likeness > best.likeness )
			best = { likeness, late: ( first - from ) * STEP };
	}
	return best;
}

const game = await start( content, { verbose: false, map: 'sp_a2_laser_stairs', before: `( ${ record } )()` } );
let failed = 0;
try
{
	await game.waitFor( /^Redownloading all lightmaps/, 240 );
	await sleep( 6000 );
	await game.command( 'volume 1; snd_musicvolume 0' );
	const begun = await game.evaluate( 'heard.length = seen.length = 0; performance.now()' );
	await game.command( 'playvideo attract_turrets' );
	await sleep( SECONDS * 1000 );
	const { heard, seen } = await game.evaluate( '( { heard, seen } )' );
	const at = ( time ) => Math.floor( ( time - begun ) / 1000 / STEP );
	const bright = Array( steps ).fill( 0 ), energy = Array( steps ).fill( 0 ), samples = Array( steps ).fill( 0 );
	for ( const [ time, value ] of seen )
		bright.fill( value, Math.max( at( time ), 0 ) );
	for ( const [ time, value, length ] of heard )
	{
		energy[at( time )] += value;
		samples[at( time )] += length;
	}
	const volume = energy.map( ( value, i ) => loudness( value, samples[i] ) );
	for ( const [ from, to ] of [ [ 2, 16 ], [ 20, 34 ] ] )
	{
		const shown = match( bright, light, from / STEP, to / STEP ), played = match( volume, loud, from / STEP, to / STEP );
		const apart = Math.round( ( played.late - shown.late ) * 1000 );
		const passed = shown.likeness > 0.9 && played.likeness > 0.9 && Math.abs( apart ) <= 100;
		failed += !passed;
		console.log( `${ passed ? 'ok  ' : 'FAIL' } ${ from } to ${ to } s: the sound comes ${ apart } ms after the picture. likeness ${ shown.likeness.toFixed( 3 ) } and ${ played.likeness.toFixed( 3 ) }` );
	}
}
catch ( error )
{
	failed++;
	console.log( `FAIL ${ error }\n${ game.lines.slice( -8 ).join( '\n' ) }` );
}
await game.close();
process.exit( failed ? 1 : 0 );
