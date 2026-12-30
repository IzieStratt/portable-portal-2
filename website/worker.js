import { AwsClient } from 'aws4fetch';
import door from './door.html';

export { Room } from './room.js';

const HEADERS = {
	// shared memory needs the first two
	'Cross-Origin-Opener-Policy': 'same-origin',
	'Cross-Origin-Embedder-Policy': 'require-corp',
	'Cross-Origin-Resource-Policy': 'same-origin',
	'Referrer-Policy': 'no-referrer',
	'X-Content-Type-Options': 'nosniff',
	'X-Robots-Tag': 'noindex',
};
const FOREVER = 'private, max-age=31536000, immutable';
const COOKIE = '__Host-key';

async function isKey( text, env )
{
	const [ given, wanted ] = await Promise.all( [ text, env.SITE_KEY ].map( ( key ) => crypto.subtle.digest( 'SHA-256', new TextEncoder().encode( key ) ) ) );
	return !!env.SITE_KEY && crypto.subtle.timingSafeEqual( given, wanted );
}

// a release never changes, and a game file is stored under its version, so both can be cached forever
function find( { pathname, searchParams }, env )
{
	const release = `releases/${ env.RELEASE }`;
	if ( pathname === '/' )
		return { key: `${ release }/index.html.br`, type: 'text/html; charset=utf-8', encoding: 'br' };
	if ( pathname === '/isolate.js' )
		return { key: `${ release }/isolate.js.br`, type: 'text/javascript', encoding: 'br' };
	if ( pathname === '/content/files.txt' )
		return { key: `${ release }/files.txt.br`, type: 'text/plain; charset=utf-8', encoding: 'br' };
	const picture = pathname.match( /^\/content\/(icon|loading\/(picture|logo|dots))\.png$/ );
	if ( picture )
		return { key: `${ release }/${ picture[1] }.png.br`, type: 'image/png', encoding: 'br' };
	const program = pathname.match( /^\/web\/([\w-]+)\/([\w-]+\.(js|wasm))$/ );
	if ( program )
		return { key: `releases/${ program[1] }/web/${ program[2] }.br`, type: program[3] === 'js' ? 'text/javascript' : 'application/wasm', encoding: 'br', cache: FOREVER };
	const version = searchParams.get( 'v' );
	if ( /^\/content\/.+\.pieces$/.test( pathname ) && /^[0-9a-f]{16}$/.test( version ) )
		return { key: `files/${ version }${ pathname.slice( '/content'.length ) }`, type: 'application/octet-stream', cache: FOREVER, direct: !!env.DIRECT_LINKS };
}

export default {
	async fetch( request, env )
	{
		const url = new URL( request.url );
		const answer = ( body, status, headers ) => new Response( body, { status, headers: { ...HEADERS, 'Cache-Control': 'no-store', ...headers } } );
		const cookie = ( key ) => ( { 'Set-Cookie': `${ COOKIE }=${ key }; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=34560000` } );

		if ( request.method === 'POST' && url.pathname === '/key' )
		{
			const length = Number( request.headers.get( 'Content-Length' ) );
			const key = length > 0 && length <= 100 ? await request.text() : '';
			return await isKey( key, env ) ? answer( null, 204, cookie( key ) ) : answer( null, 403 );
		}

		const key = request.headers.get( 'Cookie' )?.match( `(?:^|; )${ COOKIE }=([^;]*)` )?.[1] ?? '';
		// every address answers the same without the key, whether or not something is there
		if ( !await isKey( key, env ) || url.pathname === '/enter' )
			return answer( door, url.pathname === '/enter' ? 200 : 403, { 'Content-Type': 'text/html; charset=utf-8' } );

		// browsers let every website open a socket to every other one, and name the website that did
		const room = request.headers.get( 'Upgrade' ) === 'websocket' && request.headers.get( 'Origin' ) === url.origin && url.pathname.match( /^\/rooms\/([\w-]{1,64})$/ );
		if ( room )
			return env.ROOMS.getByName( room[1] ).fetch( request );

		const file = request.method === 'GET' && find( url, env );
		if ( !file )
			return answer( 'Not found', 404 );
		const bucket = new AwsClient( { accessKeyId: env.READ_KEY_ID, secretAccessKey: env.READ_KEY_SECRET, service: 's3', region: 'auto', retries: 2 } );
		// the page asks for game files in ranges, and takes a 200 for the whole file
		const range = !file.encoding && request.headers.get( 'Range' );
		const address = `${ env.BUCKET_URL }/${ file.key }`;
		// a browser follows this only when the bucket has a CORS rule for the website. the link stops working after an hour
		if ( file.direct )
			return answer( null, 302, { Location: ( await bucket.sign( `${ address }?X-Amz-Expires=3600`, { aws: { signQuery: true } } ) ).url } );
		const found = await bucket.fetch( address, { headers: range ? { Range: range } : {} } );
		if ( !found.ok )
		{
			// the bucket's own message would name the bucket
			console.error( `bucket answered ${ found.status } for ${ file.key }` );
			return answer( 'This file could not be loaded', [ 404, 416 ].includes( found.status ) ? found.status : 502 );
		}
		const headers = { 'Content-Type': file.type, 'Cache-Control': file.cache ?? 'no-cache' };
		if ( file.encoding )
			headers['Content-Encoding'] = file.encoding;
		for ( const name of [ 'Content-Length', 'Content-Range', 'ETag' ] )
			if ( found.headers.has( name ) )
				headers[name] = found.headers.get( name );
		// a browser drops a cookie after 400 days, so each visit starts that again
		if ( url.pathname === '/' )
			Object.assign( headers, cookie( key ) );
		return new Response( found.body, { status: found.status, headers: { ...HEADERS, ...headers }, encodeBody: 'manual' } );
	},
};
