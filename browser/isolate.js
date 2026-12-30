// shared memory needs two response headers. on a host that cannot send them, this service worker adds them
if ( typeof document === 'undefined' )
{
	addEventListener( 'install', () => skipWaiting() );
	addEventListener( 'activate', ( event ) => event.waitUntil( clients.claim() ) );
	addEventListener( 'fetch', ( event ) => {
		if ( ![ 'document', 'script', 'worker' ].includes( event.request.destination ) )
			return;
		event.respondWith( fetch( event.request ).then( ( reply ) => {
			const headers = new Headers( reply.headers );
			headers.set( 'Cross-Origin-Opener-Policy', 'same-origin' );
			headers.set( 'Cross-Origin-Embedder-Policy', 'require-corp' );
			return new Response( reply.body, { status: reply.status, statusText: reply.statusText, headers } );
		} ) );
	} );
}
else if ( !crossOriginIsolated && navigator.serviceWorker && !sessionStorage.isolated )
{
	// one try, so a browser that refuses does not reload forever
	sessionStorage.isolated = true;
	navigator.serviceWorker.register( 'isolate.js' ).then( () => navigator.serviceWorker.ready ).then( () => location.reload() );
}
