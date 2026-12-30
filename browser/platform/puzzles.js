// opens and saves a puzzle on the player's computer. the page's part of client/puzzles.cpp
addToLibrary({
	Puzzles_Choose__deps: [ 'Page_PuzzleChosen', 'malloc', 'free' ],
	Puzzles_Choose__proxy: 'sync',
	Puzzles_Choose: ( limit ) => {
		const input = document.createElement( 'input' );
		input.type = 'file';
		input.onchange = async () => {
			const data = new Uint8Array( await input.files[0].slice( 0, limit + 1 ).arrayBuffer().catch( () => 0 ) );
			const copy = _malloc( data.length + 1 );
			HEAPU8.set( data, copy );
			_Page_PuzzleChosen( copy, data.length );
			_free( copy );
		};
		input.click();
	},

	Puzzles_Download__deps: [ '$UTF8ToString' ],
	Puzzles_Download__proxy: 'sync',
	Puzzles_Download: ( name, data, size ) => {
		const link = document.createElement( 'a' );
		link.href = URL.createObjectURL( new Blob( [ HEAPU8.slice( data, data + size ) ], { type: 'application/octet-stream' } ) );
		link.download = UTF8ToString( name );
		link.click();
		setTimeout( () => URL.revokeObjectURL( link.href ), 60000 );
	},
});
