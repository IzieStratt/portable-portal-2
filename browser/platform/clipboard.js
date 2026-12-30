// puts text on the system's clipboard, for the game and for the link to a room
addToLibrary({
	$copyText: ( text ) => navigator.clipboard.writeText( text ),

	Clipboard_Copy__deps: [ '$copyText', '$UTF8ToString' ],
	Clipboard_Copy__proxy: 'sync',
	Clipboard_Copy: ( text ) => { copyText( UTF8ToString( text ) ).catch( ( error ) => err( String( error ) ) ); },
});
