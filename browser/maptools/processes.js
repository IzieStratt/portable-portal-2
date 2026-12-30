// starts a map tool for the game in a worker of its own. processes.cpp calls these
addToLibrary({
	$processes: [],
	Process_AddFile__deps: [ '$processes', '$UTF8ToString' ],
	Process_AddFile__proxy: 'sync',
	Process_AddFile: function( path, data, size )
	{
		( processes.files ??= [] ).push( [ UTF8ToString( path ), new Uint8Array( HEAPU8.subarray( data, data + size ) ) ] );
	},
	Process_Start__deps: [ '$processes', '$UTF8ToString', '$FS' ],
	Process_Start__proxy: 'sync',
	Process_Start: function( args )
	{
		const worker = new Worker( new URL( 'web/maptools.js', document.baseURI ) );
		const process = { worker, output: [], code: -1 };
		const files = processes.files ?? [];
		// no first level, or every tool would download that level's files ahead again
		const list = Module.files.replace( /\n.*/, '\n-' );
		processes.files = [];
		worker.onmessage = ( { data } ) => {
			if ( data.output !== undefined )
				process.output.push( ...new TextEncoder().encode( data.output ) );
			else if ( data.path )
			{
				try { FS.unlink( data.path ); } catch {}
				FS.mkdirTree( data.path.replace( /\/[^/]*$/, '' ) );
				FS.writeFile( data.path, data.bytes );
			}
			else if ( data.code !== undefined )
			{
				process.code = data.code;
				worker.terminate();
			}
		};
		worker.onerror = ( error ) => {
			console.error( error.message );
			process.code = 1;
			worker.terminate();
		};
		worker.postMessage( { start: true, args: UTF8ToString( args ).split( '\n' ), files, list } );
		return processes.push( process ) - 1;
	},
	Process_Available__deps: [ '$processes' ],
	Process_Available__proxy: 'sync',
	Process_Available: ( id ) => processes[id].output.length,
	Process_Read__deps: [ '$processes' ],
	Process_Read__proxy: 'sync',
	Process_Read: function( id, buffer, size )
	{
		const bytes = processes[id].output.splice( 0, size );
		HEAPU8.set( bytes, buffer );
		return bytes.length;
	},
	// -1 while it runs
	Process_Code__deps: [ '$processes' ],
	Process_Code__proxy: 'sync',
	Process_Code: ( id ) => processes[id].code,
	Process_Stop__deps: [ '$processes' ],
	Process_Stop__proxy: 'sync',
	Process_Stop: function( id )
	{
		processes[id].worker.terminate();
		if ( processes[id].code === -1 )
			processes[id].code = 1;
	},
});
