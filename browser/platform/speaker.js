// the page's side of sound.cpp. the browser's sound thread copies frames out of the game's memory
addToLibrary({
	$speaker: {},
	Speaker_Open__deps: [ '$speaker' ],
	Speaker_Open__proxy: 'sync',
	Speaker_Open: ( ring, frames, written, played, browser, rate ) => {
		const context = speaker.context = new AudioContext( { sampleRate: rate } );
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
				return true;
			}
		} );`;
		const url = URL.createObjectURL( new Blob( [ code ], { type: 'text/javascript' } ) );
		context.audioWorklet.addModule( url ).then( () => {
			new AudioWorkletNode( context, 'speaker', {
				numberOfInputs: 0, outputChannelCount: [ 2 ],
				processorOptions: { memory: wasmMemory.buffer, ring, frames, written, played },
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
