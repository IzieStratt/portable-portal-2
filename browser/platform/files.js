// how the game reads files from the server. this replaces emscripten's version, which asks for every size and never lets
// go of a piece. here memory holds the pieces used last, and the browser stores every piece for the next visit. the server
// and the browser's storage hold a file as compressed pieces, one after another
addToLibrary({
	_wasmfs_create_fetch_backend_js__deps: [ '_wasmfs_fetch_get_file_url', 'Files_List', '$UTF8ToString' ],
	_wasmfs_create_fetch_backend_js: async function( backend )
	{
		const pieceSize = 512 << 10;
		const memoryLimit = 256 << 20;
		// browsers open six connections to a server without http/2, and the game's own reads need some
		const downloadsAhead = 4;
		// a run of pieces from ahead.pieces, and how much that is not needed one may hold
		const runSize = 8e6, runGap = 25e4;
		// the address of the files, the first level, then a line for each file: a version that changes with the content,
		// the size, the compressed size of each piece and the path
		const [ base, firstMap, ...lines ] = UTF8ToString( _Files_List() ).trim().split( '\n' );
		const list = new Map( lines.map( ( line ) => {
			const [ , version, size, sizes, path ] = line.match( /^(\S+) (\d+) (\S+) (.*)$/ );
			return [ path, { size: Number( size ), sizes, url: `${ base }/${ path.split( '/' ).map( encodeURIComponent ).join( '/' ) }.pieces?v=${ version }` } ];
		} ) );
		const files = new Map();
		function find( file )
		{
			if ( !files.has( file ) )
			{
				const path = UTF8ToString( __wasmfs_fetch_get_file_url( file ) ).replace( /^\/+/, '' );
				files.set( file, { ...list.get( path ), map: path.match( /\/maps\/(?:puzzlemaker\/)?([^/]+)\.bsp$/ )?.[1], movie: path.endsWith( '.bik' ) } );
			}
			return files.get( file );
		}

		// by address, in the order of their last use. a piece that is still on its way is a promise
		const memory = new Map();
		let held = 0;

		// browsers give storage only to secure pages, and can run out of it
		let store;
		const stored = new Set();
		const opened = ( async () => {
			const opening = await caches.open( 'portal2-files' );
			const current = new Set( Array.from( list.values(), ( { url } ) => url ) );
			for ( const { url } of await opening.keys() )
			{
				if ( current.has( url.replace( /&piece=.*/, '' ) ) )
					stored.add( url );
				else
					opening.delete( url );
			}
			store = opening;
		} )().catch( () => {} );

		// where each piece starts, and where the last one ends
		function starts( file )
		{
			let end = 0;
			return file.starts ??= [ 0, ...file.sizes.split( ',' ).map( ( size ) => end += Number( size ) ) ];
		}

		const unpack = async ( bytes ) => new Uint8Array( await new Response( new Blob( [ bytes ] ).stream()
			.pipeThrough( new DecompressionStream( 'gzip' ) ) ).arrayBuffer() );

		const addresses = new Map();
		// the query tells the host nothing, but keeps the pieces apart in caches on the way
		async function ask( url, key, start, end )
		{
			const get = ( address ) => fetch( address, {
				// the browser would keep a second copy
				cache: 'no-store',
				headers: { Range: `bytes=${ start }-${ end - 1 }` },
			} );
			// a host can send the page on to an address that holds the whole file for a while. pieces of the file that are
			// asked for together wait for the first one's address
			const address = addresses.has( url ) && await addresses.get( url );
			let reply = address && await get( address ).catch( () => {} );
			if ( !reply?.ok )
			{
				const asked = get( key );
				addresses.set( url, asked.then( ( { redirected, url } ) => redirected && url, () => {} ) );
				reply = await asked;
			}
			if ( !reply.ok )
				throw new Error( `${ url }: ${ reply.status }` );
			return reply;
		}

		function save( key, bytes )
		{
			return { bytes, saving: store?.put( key, new Response( bytes ) ).then( () => stored.add( key ) ).catch( () => {} ) };
		}

		// resolves with the compressed bytes, and with a promise for when they are stored
		async function download( file, index, key )
		{
			const [ start, end ] = starts( file ).slice( index, index + 2 );
			const run = runs.get( key );
			if ( run )
			{
				fetchRun( run );
				const found = await run.pieces.get( key ).promise;
				if ( found )
					return found;
			}
			const reply = await ask( file.url, key, start, end );
			let bytes = new Uint8Array( await reply.arrayBuffer() );
			// a server without ranges sends the whole file
			if ( reply.status !== 206 )
				bytes = bytes.slice( start, end );
			if ( bytes.length !== end - start )
				throw new Error( `${ file.url }: ${ bytes.length } bytes from ${ start }, not ${ end - start }` );
			return save( key, bytes );
		}

		// the pieces that levels read are also in one file, where the pieces of a level are close together. a run is a part of it
		const runs = new Map();
		// full storage keeps nothing, and these need not come again before the game asks
		const arrived = new Set();
		function fetchRun( run )
		{
			return run.done ??= ( async () => {
				const reply = await ask( run.url, `${ run.url }&start=${ run.start }`, run.start, run.end );
				const reader = reply.body.getReader();
				if ( reply.status !== 206 )
					return reader.cancel();
				let part = new Uint8Array(), at = 0;
				for ( const [ key, { size, resolve } ] of run.pieces )
				{
					const bytes = new Uint8Array( size );
					for ( let filled = 0; filled < size; )
					{
						if ( at === part.length )
						{
							const { done, value } = await reader.read();
							if ( done )
								return;
							part = value;
							at = 0;
						}
						const some = part.subarray( at, at + size - filled );
						bytes.set( some, filled );
						filled += some.length;
						at += some.length;
					}
					const found = save( key, bytes );
					arrived.add( key );
					resolve( found );
					await found.saving;
				}
			} )().catch( () => {} ).then( () => {
				// what did not come is downloaded alone
				for ( const [ key, { resolve } ] of run.pieces )
				{
					resolve();
					runs.delete( key );
				}
				// the plan keeps the run, and the run would keep its bytes
				run.pieces.clear();
			} );
		}

		let order;
		async function planRuns( pieces )
		{
			order ??= ( async () => {
				const known = list.get( 'ahead/order.txt' );
				if ( !known )
					return;
				const [ version, ...lines ] = new TextDecoder().decode( await wholeFile( known ) ).trim().split( '\n' );
				let end = 0;
				const places = [];
				for ( const line of lines )
				{
					const [ , index, path ] = line.match( /^(\d+) (.*)$/ ), file = list.get( path );
					const [ from, to ] = starts( file ).slice( +index, +index + 2 );
					places.push( { key: pieceKey( file, +index ), start: end, end: end += to - from } );
				}
				return { url: `${ base }/ahead.pieces?v=${ version }`, places, at: new Map( places.map( ( { key }, i ) => [ key, i ] ) ) };
			} )().catch( () => {
				// this level gets single pieces, and the next one tries again
				order = undefined;
			} );
			const found = await order;
			if ( !found )
				return;
			const { url, places, at } = found, planned = [];
			const wanted = pieces.map( ( { key }, rank ) => ( { rank, i: at.get( key ) } ) ).filter( ( { i } ) => i !== undefined ).sort( ( a, b ) => a.i - b.i );
			let run;
			for ( const { rank, i } of wanted )
			{
				if ( !run || places[i].start - run.end > runGap || places[i].end - run.start > runSize )
					planned.push( run = { url, start: places[i].start, first: i, rank } );
				run.end = places[i].end;
				run.last = i;
				run.rank = Math.min( run.rank, rank );
			}
			for ( const run of planned )
			{
				run.pieces = new Map( places.slice( run.first, run.last + 1 ).map( ( { key, start, end } ) => [ key, { size: end - start, ...Promise.withResolvers() } ] ) );
				for ( const key of run.pieces.keys() )
					if ( !stored.has( key ) && !downloads.has( key ) )
						runs.set( key, run );
			}
			return planned.sort( ( a, b ) => a.rank - b.rank );
		}

		const downloads = new Map();
		function downloadOnce( file, index, key )
		{
			let found = downloads.get( key );
			if ( !found )
			{
				found = download( file, index, key );
				downloads.set( key, found );
				found.then( ( { saving } ) => saving ).catch( () => {} ).then( () => downloads.delete( key ) );
			}
			return found;
		}

		async function load( file, index, key )
		{
			await opened;
			if ( stored.has( key ) )
			{
				const saved = await store.match( key ).catch( () => {} );
				if ( saved )
					return unpack( await saved.arrayBuffer() );
			}
			return unpack( ( await downloadOnce( file, index, key ) ).bytes );
		}

		// stores the pieces that a level is known to read, in that order, before the game asks. ahead.mjs writes the lists
		let mapAhead;
		async function fetchAhead( map )
		{
			const known = list.get( `ahead/${ map }.txt` );
			if ( !known?.size || map === mapAhead )
				return;
			mapAhead = map;
			await opened;
			if ( !store )
				return;
			const pieces = [];
			for ( const line of new TextDecoder().decode( await wholeFile( known ) ).trim().split( '\n' ) )
			{
				const [ , start, path ] = line.match( /^(\d+) (.*)$/ ), file = list.get( path );
				if ( !file )
					continue;
				const index = Math.floor( start / pieceSize ), key = pieceKey( file, index );
				if ( !stored.has( key ) && !memory.has( key ) )
					pieces.push( { file, index, key } );
			}
			const planned = ( await planRuns( pieces ) ?? [] ).values(), wanted = pieces.values();
			// the first run has what the game waits for as it starts. on a slow connection, others beside it would delay that
			const start = map === firstMap && planned.next().value;
			if ( start )
				await fetchRun( start );
			for ( let i = 0; i < downloadsAhead; i++ )
				( async () => {
					for ( const run of planned )
					{
						if ( map !== mapAhead )
							return;
						await fetchRun( run );
					}
					for ( const { file, index, key } of wanted )
					{
						if ( map !== mapAhead )
							return;
						if ( !stored.has( key ) && !memory.has( key ) && !arrived.has( key ) )
							await ( await downloadOnce( file, index, key ) ).saving;
					}
				} )().catch( () => {} );
		}
		fetchAhead( firstMap );

		async function wholeFile( file )
		{
			const parts = await Promise.all( starts( file ).slice( 1 ).map( ( _, i ) => piece( file, i ) ) );
			return new Blob( parts ).arrayBuffer();
		}

		function pieceKey( file, index )
		{
			return `${ file.url }&piece=${ index }`;
		}

		function piece( file, index )
		{
			const key = pieceKey( file, index );
			let found = memory.get( key );
			memory.delete( key );
			found ??= load( file, index, key ).then( ( bytes ) => {
				memory.set( key, bytes );
				held += bytes.length;
				for ( const [ oldest, old ] of memory )
				{
					if ( held <= memoryLimit )
						break;
					if ( old instanceof Promise )
						continue;
					memory.delete( oldest );
					held -= old.length;
				}
				return bytes;
			}, ( error ) => {
				memory.delete( key );
				throw error;
			} );
			memory.set( key, found );
			return found;
		}

		wasmFS$backends[backend] = {
			async allocFile( file ) {},
			async freeFile( file ) { files.delete( file ); },
			async write() { return -{{{ cDefs.EROFS }}}; },
			async getSize( file ) { return find( file ).size; },
			async read( name, buffer, length, offset )
			{
				const file = find( name );
				if ( file.map )
					fetchAhead( file.map );
				const end = Math.min( offset + length, file.size );
				if ( offset >= end )
					return 0;
				const first = Math.floor( offset / pieceSize ), wanted = [];
				for ( let i = first; i * pieceSize < end; i++ )
					wanted.push( piece( file, i ) );
				// a movie plays while it downloads
				const next = first + wanted.length;
				if ( file.movie && next * pieceSize < file.size )
					Promise.resolve( piece( file, next ) ).catch( () => {} );
				try
				{
					( await Promise.all( wanted ) ).forEach( ( bytes, i ) => {
						const start = ( first + i ) * pieceSize;
						const from = Math.max( offset - start, 0 );
						HEAPU8.set( bytes.subarray( from, end - start ), buffer + start + from - offset );
					} );
				}
				catch ( error )
				{
					err( String( error ) );
					return -{{{ cDefs.EIO }}};
				}
				return end - offset;
			},
		};
	},
});
