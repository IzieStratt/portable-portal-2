// the page's side of sound.cpp. the browser's sound thread copies frames out of the game's memory
addToLibrary({
	$speaker: {},
	Speaker_Open__deps: [ '$speaker' ],
	Speaker_Open__proxy: 'sync',
	Speaker_Open: ( ring, frames, written, played, browser, prefill, rate ) => {
		const context = speaker.context = new AudioContext( { sampleRate: rate } );
		// read by the measurements: [0] quanta with no sound ready, [1] quanta played
		const meter = new Int32Array( new SharedArrayBuffer( 8 ) );
		// the engine's run-ahead in frames, read each block. the page may change it
		window.speakerPrefill = ( frames ) => Atomics.store( HEAPU32, prefill >> 2, frames >>> 0 );
		window.speakerStats = () => {
			const w = Atomics.load( HEAPU32, written >> 2 ), p = Atomics.load( HEAP32, played >> 2 );
			return { rate: context.sampleRate, queuedFrames: ( w - p ) | 0, queuedMs: ( ( w - p ) | 0 ) * 1000 / context.sampleRate,
				baseLatencyMs: ( context.baseLatency || 0 ) * 1000, outputLatencyMs: ( context.outputLatency || 0 ) * 1000,
				underrunQuanta: Atomics.load( meter, 0 ), quanta: Atomics.load( meter, 1 ), state: context.state };
		};
		const stop = new AbortController(), { signal } = stop;
		speaker.stop = stop;
		function update()
		{
			Atomics.store( HEAPU32, browser >> 2, document.hidden ? 2 : context.state === 'running' ? 1 : 0 );
			Atomics.notify( HEAP32, browser >> 2 );
		}
		update();
		context.addEventListener( 'statechange', update, { signal } );
		document.addEventListener( 'visibilitychange', () => {
			update();
			document.hidden ? context.suspend() : context.resume();
		}, { signal } );
		for ( const type of [ 'pointerup', 'keydown' ] )
			window.addEventListener( type, () => { context.state === 'suspended' && context.resume(); }, { capture: true, signal } );
		const code = `registerProcessor( 'speaker', class extends AudioWorkletProcessor {
			constructor( { processorOptions: o } )
			{
				super();
				this.ring = new Int16Array( o.memory, o.ring, o.frames * 2 );
				this.written = new Uint32Array( o.memory, o.written, 1 );
				this.played = new Int32Array( o.memory, o.played, 1 );
				this.meter = new Int32Array( o.meter );
			}
			process( inputs, [ [ left, right ] ] )
			{
				const from = Atomics.load( this.played, 0 );
				if ( ( Atomics.load( this.written, 0 ) - from | 0 ) >= left.length )
				{
					for ( let i = 0; i < left.length; i++ )
					{
						const at = ( ( from + i ) >>> 0 ) % ( this.ring.length / 2 ) * 2;
						left[i] = this.ring[at] / 32768;
						right[i] = this.ring[at + 1] / 32768;
					}
					Atomics.add( this.played, 0, left.length );
					Atomics.notify( this.played, 0 );
				}
				else
					Atomics.add( this.meter, 0, 1 );
				Atomics.add( this.meter, 1, 1 );
				return true;
			}
		} );`;
		const url = URL.createObjectURL( new Blob( [ code ], { type: 'text/javascript' } ) );
		context.audioWorklet.addModule( url ).then( () => {
			new AudioWorkletNode( context, 'speaker', {
				numberOfInputs: 0, outputChannelCount: [ 2 ],
				processorOptions: { memory: wasmMemory.buffer, ring, frames, written, played, meter: meter.buffer },
			} ).connect( context.destination );
		} ).catch( ( error ) => err( `no sound: ${ error }` ) ).finally( () => URL.revokeObjectURL( url ) );
	},
	Speaker_Close__deps: [ '$speaker' ],
	Speaker_Close__proxy: 'sync',
	Speaker_Close: () => {
		speaker.stop.abort();
		speaker.context.close();
	},
});
