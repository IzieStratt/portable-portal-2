#!/usr/bin/env node
// The whole website on this computer, with a stand-in for the bucket. Nothing leaves the computer.
//   node tools/tests/website/site.mjs CONTENT [--serve]
// It sends CONTENT with website/site.mjs, then asks for everything without a key, with a wrong one and with the right one.
// With --serve it stays up and prints a link to open. Run npm ci in website first
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { gunzipSync } from 'node:zlib';

const root = resolve( import.meta.dirname, '../../..' ), website = join( root, 'website' );
const require = createRequire( createRequire( join( website, 'package.json' ) ).resolve( 'wrangler/package.json' ) );
const { Miniflare } = require( 'miniflare' );
const content = resolve( process.argv[2] ), serve = process.argv.includes( '--serve' );
const folder = mkdtempSync( join( root, 'build_browser/site-' ) );
const settings = join( folder, 'settings.env' );
const key = 'the-right-key-for-the-test', write = { accessKeyId: 'local-id', secretAccessKey: 'local-secret' };
const site = 'http://localhost:8801', bucketSite = 'http://localhost:8802', bucketUrl = `${ bucketSite }/cdn-cgi/local/r2/s3/games`;
const tool = ( ...words ) => execFileSync( 'node', [ join( website, 'site.mjs' ), ...words ], { encoding: 'utf8', maxBuffer: 1 << 28,
	stdio: [ 'ignore', 'pipe', 'pipe' ], env: { ...process.env, SITE_SETTINGS: settings } } );

const start = ( port, name, code, env, modules, exports ) => new Miniflare( { port, logRequests: false, cf: false, telemetry: { enabled: false }, resourcePersistencePath: join( folder, name ), workers: [ { config: {
	name, compatibilityDate: '2026-12-01', env, exports, manifest: { mainModule: 'index.js', modulesRoot: folder, modules: { 'index.js': { type: 'esm', contents: code }, ...modules } } } } ] } );
const bucket = start( 8802, 'bucket', 'export default { fetch: () => new Response() }', { GAMES: { type: 'r2', name: 'games', dev: { experimentalS3Credentials: write } } } );
let worker, direct;
async function end()
{
	await Promise.all( [ worker?.dispose(), direct?.dispose(), bucket.dispose() ] );
	rmSync( folder, { recursive: true, force: true } );
}

try
{
	await bucket.ready;
	writeFileSync( settings, `SITE_ADDRESS=site.test\nBUCKET_URL=${ bucketUrl }\nREAD_KEY_ID=${ write.accessKeyId }\nREAD_KEY_SECRET=${ write.secretAccessKey }\nWRITE_KEY_ID=${ write.accessKeyId }\nWRITE_KEY_SECRET=${ write.secretAccessKey }\nSITE_KEY=${ key }\nRELEASE=\n` );

	const games = await bucket.getR2Bucket( 'GAMES' );
	await games.put( 'something-else.txt', 'x' );
	assert.throws( () => tool( 'upload', content ), /holds something else/ );
	await games.delete( 'something-else.txt' );

	const tested = tool( 'test-bucket' );
	assert.match( tested, /The bucket is ready/ );
	assert.equal( ( await games.list() ).objects.length, 0, 'the test file is still there' );

	const sent = tool( 'upload', content );
	console.log( sent.trim().split( '\n' ).slice( -2 ).join( '\n' ) );
	const id = sent.match( /Sent release (\w+)/ )[1];
	assert.match( sent, new RegExp( `(\\d+) of \\1 game files checked, \\1 sent` ) );
	assert.match( tool( 'upload', content ), /(\d+) of \1 game files checked, 0 sent/ );
	assert.equal( tool( 'releases' ).trim(), id );

	const built = join( folder, 'built' );
	execFileSync( 'npx', [ 'wrangler', 'deploy', '--dry-run', '--outdir', built, '--domain', 'site.test', '--var', `RELEASE:${ id }` ], { cwd: website, stdio: 'pipe' } );
	const door = readdirSync( built ).find( ( name ) => name.endsWith( '.html' ) );
	const secrets = { SITE_KEY: key, BUCKET_URL: bucketUrl, READ_KEY_ID: write.accessKeyId, READ_KEY_SECRET: write.secretAccessKey };
	assert.deepEqual( JSON.parse( readFileSync( join( website, 'wrangler.jsonc' ) ) ).secrets.required, Object.keys( secrets ) );
	const startSite = ( port, name, more ) => start( port, name, readFileSync( join( built, 'worker.js' ), 'utf8' ),
		{ ROOMS: { type: 'durable-object', worker: name, exportName: 'Room' }, ...Object.fromEntries( Object.entries( { ...secrets, RELEASE: id, ...more } ).map( ( [ name, value ] ) => [ name, { type: 'text', value } ] ) ) },
		{ [door]: { type: 'text', contents: readFileSync( join( built, door ), 'utf8' ) } }, { Room: { type: 'durable-object', storage: 'sqlite' } } );
	worker = startSite( 8801, 'site' );
	await worker.ready;

	const lines = readFileSync( join( content, 'pieces/files.txt' ), 'utf8' ).trim().split( '\n' );
	const files = lines.map( ( line ) => {
		const [ , version, size, sizes, path ] = line.match( /^(\S+) (\d+) (\S+) (.*)$/ );
		return { size: Number( size ), sizes: sizes.split( ',' ).map( Number ), path, url: `/content/${ path.split( '/' ).map( encodeURIComponent ).join( '/' ) }.pieces?v=${ version }&piece=1` };
	} );
	const large = files.find( ( { sizes } ) => sizes.length > 2 );
	const passed = [ '/', '/isolate.js', '/content/files.txt', ...[ 'portal2.js', 'portal2.wasm', 'maptools.js', 'maptools.wasm' ].map( ( name ) => `/web/${ id }/${ name }` ) ];
	for ( const name of [ 'icon.png', 'loading/picture.png', 'loading/logo.png', 'loading/dots.png' ] )
		if ( existsSync( join( content, 'pieces', name ) ) )
			passed.push( `/content/${ name }` );
	const get = ( path, headers ) => fetch( site + path, { redirect: 'manual', headers } );
	const enter = ( body ) => fetch( `${ site }/key`, { method: 'POST', body } );

	const doors = new Set();
	for ( const headers of [ {}, { Cookie: '__Host-key=wrong' }, { Cookie: `__Host-key=${ key }x` }, { Cookie: '__Host-key=' }, { Cookie: `key=${ key }` } ] )
		for ( const path of [ ...passed, '/content/icon.png', large.url, '/nothing', '/web/nothing/portal2.js', `/?key=${ key }` ] )
		{
			const reply = await get( path, headers );
			assert.equal( reply.status, 403, path );
			doors.add( JSON.stringify( [ ...reply.headers ].filter( ( [ name ] ) => name !== 'date' ) ) + await reply.text() );
		}
	assert.equal( doors.size, 1, 'an address answers differently without the key' );
	assert.doesNotMatch( [ ...doors ][0], /portal|valve|wasm|\.js|\.txt|pieces|\/content/i );
	for ( const body of [ '', 'wrong', `${ key }x`, key.slice( 1 ), 'x'.repeat( 1e6 ) ] )
	{
		const reply = await enter( body );
		assert.deepEqual( [ reply.status, reply.headers.get( 'Set-Cookie' ) ], [ 403, null ] );
	}

	const opened = await enter( key );
	assert.equal( opened.status, 204 );
	assert.match( opened.headers.get( 'Set-Cookie' ), /Path=\/; Secure; HttpOnly; SameSite=Lax/ );
	const signedIn = { Cookie: opened.headers.get( 'Set-Cookie' ).split( ';' )[0] };
	for ( const path of passed )
	{
		const reply = await get( path, signedIn );
		assert.equal( reply.status, 200, path );
		if ( path.endsWith( '.png' ) )
			assert.equal( reply.headers.get( 'Content-Type' ), 'image/png' );
		assert.equal( reply.headers.get( 'Cross-Origin-Opener-Policy' ), 'same-origin' );
		assert.equal( reply.headers.get( 'Cross-Origin-Embedder-Policy' ), 'require-corp' );
		assert.match( reply.headers.get( 'Cache-Control' ), path.startsWith( '/web/' ) ? /immutable/ : /no-cache/ );
		const digest = ( data ) => createHash( 'sha256' ).update( data ).digest( 'hex' ), body = Buffer.from( await reply.arrayBuffer() );
		if ( path === '/' )
			assert.ok( body.includes( `'web/${ id }/portal2.js'` ) && body.includes( 'rooms: true' ) );
		else if ( path.endsWith( '/portal2.js' ) )
			assert.equal( digest( body.toString().replace( `web/${ id }/maptools.js`, 'web/maptools.js' ) ), digest( readFileSync( join( root, 'build_browser/web/portal2.js' ) ) ) );
		else
			assert.equal( digest( body ), digest( readFileSync( path.startsWith( '/web/' ) ? join( root, 'build_browser/web', path.split( '/' ).at( -1 ) )
				: path === '/isolate.js' ? join( root, 'browser/isolate.js' ) : join( content, 'pieces', path.slice( '/content/'.length ) ) ) ), path );
	}
	for ( const path of [ '/nothing', '/web/nothing/portal2.js', '/content/portal2/x.pieces', '/content/files.txt.pieces?v=../../releases' ] )
		assert.equal( ( await get( path, signedIn ) ).status, 404, path );

	// the second piece of a large file, and some others
	const some = [ large, ...files.filter( ( { size }, i ) => size && i % 20 === 0 ) ];
	for ( const file of some )
	{
		const index = Math.min( 1, file.sizes.length - 1 ), start = index ? file.sizes[0] : 0;
		const reply = await get( file.url, { ...signedIn, Range: `bytes=${ start }-${ start + file.sizes[index] - 1 }` } );
		assert.equal( reply.status, 206, file.path );
		assert.equal( reply.headers.get( 'Content-Encoding' ), null );
		const original = readFileSync( join( content, file.path ) ).subarray( index * ( 512 << 10 ), ( index + 1 ) * ( 512 << 10 ) );
		assert.ok( gunzipSync( Buffer.from( await reply.arrayBuffer() ) ).equals( original ), file.path );
	}

	// a room passes messages between one host and one guest, and only to pages of this website that have the key
	const enterRoom = async ( room, player, id, headers = { ...signedIn, Origin: site } ) => {
		const socket = new WebSocket( `${ site }/rooms/${ room }?player=${ player }&id=${ id }`, { headers } ), got = [];
		socket.binaryType = 'arraybuffer';
		socket.onmessage = ( { data } ) => got.push( ...new Uint8Array( data ) );
		const closed = new Promise( ( done ) => socket.onclose = ( { code, reason } ) => done( `${ code } ${ reason }` ) );
		await Promise.race( [ closed, new Promise( ( done ) => socket.onopen = done ) ] );
		return { socket, got, closed, send: ( ...bytes ) => socket.send( new Uint8Array( bytes ) ) };
	};
	const arrived = () => new Promise( ( done ) => setTimeout( done, 300 ) );
	const [ host, guest, elsewhere ] = [ await enterRoom( 'one', 'host', 1 ), await enterRoom( 'one', 'guest', 2 ), await enterRoom( 'two', 'guest', 3 ) ];
	host.send( 1, 2, 3 );
	guest.send( 4, 5 );
	assert.equal( await ( await enterRoom( 'one', 'guest', 4 ) ).closed, '4000 This room already has a guest' );
	const again = await enterRoom( 'one', 'guest', 2 );
	assert.equal( await guest.closed, '4001 This player joined again' );
	host.send( 6 );
	again.send( 7 );
	await arrived();
	assert.deepEqual( [ host.got, guest.got, again.got, elsewhere.got ], [ [ 4, 5, 7 ], [ 1, 2, 3 ], [ 6 ], [] ] );
	again.socket.close();
	await again.closed;
	const other = await enterRoom( 'one', 'guest', 4 );
	host.send( 8 );
	await arrived();
	assert.deepEqual( other.got, [ 8 ] );
	for ( const headers of [ { Origin: site }, { Cookie: '__Host-key=wrong', Origin: site }, { ...signedIn, Origin: 'https://other.test' }, signedIn ] )
		assert.match( await ( await enterRoom( 'one', 'host', 1, headers ) ).closed, /^1006/ );
	for ( const { socket } of [ host, other, elsewhere ] )
		socket.close();

	// with direct links, the bucket gives out one file for an hour and nothing without the signature
	direct = startSite( 8803, 'direct', { DIRECT_LINKS: 'yes' } );
	await direct.ready;
	const ask = ( headers ) => fetch( `http://localhost:8803${ large.url }`, { redirect: 'manual', headers } );
	assert.equal( ( await ask( {} ) ).status, 403 );
	const moved = await ask( signedIn ), address = moved.headers.get( 'Location' );
	assert.equal( moved.status, 302 );
	assert.equal( new URL( address ).searchParams.get( 'X-Amz-Expires' ), '3600' );
	const part = await fetch( address, { headers: { Range: `bytes=0-${ large.sizes[0] - 1 }` } } );
	assert.equal( part.status, 206 );
	assert.ok( gunzipSync( Buffer.from( await part.arrayBuffer() ) ).equals( readFileSync( join( content, large.path ) ).subarray( 0, 512 << 10 ) ) );
	assert.ok( ( await fetch( address.split( '?' )[0] ) ).status >= 400 );
	assert.ok( ( await fetch( address.replace( '.pieces?', '.piecez?' ) ) ).status >= 400 );
	console.log( `No key, wrong keys and the right key answer as they should. ${ some.length } game files came back whole` );

	if ( serve )
	{
		console.log( `Open ${ site }/enter#${ key }` );
		await new Promise( ( done ) => [ 'SIGINT', 'SIGTERM' ].forEach( ( name ) => process.once( name, done ) ) );
	}
}
finally
{
	await end();
}
