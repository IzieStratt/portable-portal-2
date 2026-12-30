// carries the game's packets to the other player of a room. ?room=NAME&map=LEVEL hosts a level, and ?room=NAME joins it.
// a website with a relay sets Module.rooms. without one, a room connects two pages of one browser
addToLibrary({
	$Net__deps: [ '$copyText' ],
	$Net: {
		hostAddress: 0x0a000001,

		// port 0 is for the pages themselves: the guest asks for the level with a number for its page, and the host answers 1 when it runs
		post( to, fromPort, toPort, bytes = [] )
		{
			const message = new Uint8Array( 16 + bytes.length );
			new Uint32Array( message.buffer, 0, 4 ).set( [ Net.address, to, fromPort, toPort ] );
			message.set( bytes, 16 );
			Net.send( message.buffer );
		},

		connect( address, onmessage, wait = 1000 )
		{
			const socket = new WebSocket( address );
			socket.binaryType = 'arraybuffer';
			socket.onmessage = onmessage;
			// the game expects a slow connection to lose packets, and falls behind when they arrive late instead
			Net.send = ( message ) => socket.readyState === WebSocket.OPEN && socket.bufferedAmount < 16384 && socket.send( message );
			socket.onopen = () => {
				wait = 1000;
				_Page_Connected( 1 );
			};
			let timer;
			socket.onclose = ( { code } ) => {
				_Page_Connected( 0 );
				if ( code === 4000 )
					_Page_RoomFull();
				else if ( code !== 4001 )
					timer = setTimeout( Net.connect, wait, address, onmessage, Math.min( wait * 2, 16000 ) );
			};
			Net.disconnect = () => {
				socket.onclose = null;
				socket.close();
				clearTimeout( timer );
			};
		},

		// some browsers only copy during a click or key, so while the host waits, each one tries again
		copy: () => copyText( Net.link ).then( () => _Page_Copied(), () => {} ),
		copyOnInput( wanted )
		{
			for ( const type of [ 'pointerup', 'keydown' ] )
				window[wanted ? 'addEventListener' : 'removeEventListener']( type, Net.copy, true );
		},
	},

	// 1 when the website has a relay, 2 when the page's address names a room, 4 when that name can work
	Net_Look__deps: [ 'Page_Hidden' ],
	Net_Look__proxy: 'sync',
	Net_Look: () => {
		const room = new URLSearchParams( location.search ).get( 'room' );
		const onVisibility = () => _Page_Hidden( document.hidden );
		document.addEventListener( 'visibilitychange', onVisibility );
		onVisibility();
		return ( Module['rooms'] ? 1 : 0 ) + ( room === null ? 0 : 2 ) + ( /^[\w-]{1,64}$/.test( room ?? '' ) ? 4 : 0 );
	},

	Net_Join__deps: [ '$Net', '$stackSave', '$stackRestore', '$stackAlloc', 'Page_Packet', 'Page_Guest', 'Page_HostAnswer', 'Page_Connected', 'Page_RoomFull', 'Page_Copied' ],
	Net_Join__proxy: 'sync',
	// a new room gets a random name, and a link to copy
	Net_Join: ( hosting, create ) => {
		const room = create ? crypto.randomUUID().slice( 0, 8 ) : new URLSearchParams( location.search ).get( 'room' );
		if ( create )
		{
			Net.link = new URL( `?room=${ room }`, location.origin + location.pathname ).href;
			Net.copy();
			Net.copyOnInput( true );
		}
		Net.guestPage = 0;
		// a guest that loads its page again has to be the same player to the host
		sessionStorage.netAddress ??= 0x0a000002 + Math.floor( Math.random() * 0xfffff0 );
		Net.address = hosting ? Net.hostAddress : Number( sessionStorage.netAddress );
		Net.page = 1 + Math.floor( Math.random() * 0xfffffffe );
		const onmessage = ( { data } ) => {
			const [ from, to, fromPort, toPort ] = new Uint32Array( data, 0, 4 );
			if ( to !== Net.address )
				return;
			if ( !toPort )
			{
				if ( !hosting )
					return _Page_HostAnswer( fromPort );
				Net.copyOnInput( false );
				const returned = Net.guestPage && Net.guestPage !== fromPort;
				Net.guestPage = fromPort;
				return Net.post( from, _Page_Guest( returned ), 0 );
			}
			const bytes = new Uint8Array( data, 16 ), stack = stackSave(), copy = stackAlloc( bytes.length );
			HEAPU8.set( bytes, copy );
			_Page_Packet( toPort, from, fromPort, copy, bytes.length );
			stackRestore( stack );
		};
		if ( Module['rooms'] )
			Net.connect( `rooms/${ room }?player=${ hosting ? 'host' : 'guest' }&id=${ sessionStorage.netAddress }`, onmessage );
		else
		{
			const channel = new BroadcastChannel( `portal2-room-${ room }` );
			channel.onmessage = onmessage;
			Net.send = ( message ) => channel.postMessage( message );
			Net.disconnect = () => channel.close();
			_Page_Connected( 1 );
		}
	},

	// the page's next load must not go back to the room
	Net_Leave__deps: [ '$Net' ],
	Net_Leave__proxy: 'sync',
	Net_Leave: () => {
		Net.disconnect();
		Net.send = () => {};
		Net.copyOnInput( false );
		const address = new URL( location );
		address.searchParams.delete( 'room' );
		address.searchParams.delete( 'map' );
		history.replaceState( null, '', address );
	},

	Net_Link__deps: [ '$Net', '$stringToNewUTF8' ],
	Net_Link__proxy: 'sync',
	Net_Link: () => stringToNewUTF8( Net.link ),

	Net_Copy__deps: [ '$Net' ],
	Net_Copy__proxy: 'sync',
	Net_Copy: () => { Net.copy(); },

	Net_Hello__deps: [ '$Net' ],
	Net_Hello__proxy: 'async',
	Net_Hello: () => Net.post( Net.hostAddress, Net.page, 0 ),

	Net_Send__deps: [ '$Net', 'free' ],
	Net_Send__proxy: 'async',
	Net_Send: ( fromPort, to, toPort, data, size ) => {
		Net.post( to >>> 0, fromPort, toPort, HEAPU8.subarray( data, data + size ) );
		_free( data );
	},
});
