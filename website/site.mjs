#!/usr/bin/env node
// Puts the browser version on a private website. Run it without a command for help
import { spawnSync } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import { createReadStream, existsSync, mkdtempSync, openAsBlob, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { parseEnv } from 'node:util';
import { brotliCompressSync, constants } from 'node:zlib';
import { AwsClient } from 'aws4fetch';

const HELP = `node website/site.mjs COMMAND

  setup ADDRESS       write website/settings.env with a new key, for you to fill in. ADDRESS is like portal2.example.com
  test-bucket         send one small text file, check everything the website needs from the bucket, and delete the file
  check CONTENT       show what upload would send. sends nothing
  upload CONTENT      send a release to the bucket. the website does not change
  releases            list the releases in the bucket
  live RELEASE        put a release on the website. an older one goes back to it
  link                show the link for friends
  new-key             replace the key. every older link and signed-in browser stops working

CONTENT is a folder that browser/content.py prepared, such as build_browser/retail.`;
// what the page itself shows. worker.js names them too
const PICTURES = [ 'icon.png', 'loading/picture.png', 'loading/logo.png', 'loading/dots.png' ];
const root = resolve( import.meta.dirname, '..' );
const settingsPath = process.env.SITE_SETTINGS ?? join( import.meta.dirname, 'settings.env' );

function stop( text )
{
	console.error( text );
	process.exit( 1 );
}

function settings( ...needed )
{
	if ( !existsSync( settingsPath ) )
		stop( 'Run setup first' );
	const found = parseEnv( readFileSync( settingsPath, 'utf8' ) );
	// the bucket can also come from the environment
	const { PORTAL2_SITE_S3_ENDPOINT: endpoint, PORTAL2_SITE_BUCKET: name } = process.env;
	found.BUCKET_URL ||= endpoint && name && `${ endpoint.replace( /\/+$/, '' ) }/${ name }`;
	for ( const kind of [ 'WRITE', 'READ' ] )
	{
		// a system with a single key uses it for both
		found[`${ kind }_KEY_ID`] ||= process.env[`PORTAL2_SITE_${ kind }_KEY_ID`] || found.WRITE_KEY_ID;
		found[`${ kind }_KEY_SECRET`] ||= process.env[`PORTAL2_SITE_${ kind }_SECRET`] || found.WRITE_KEY_SECRET;
	}
	const missing = [ 'BUCKET_URL', 'READ_KEY_ID', 'READ_KEY_SECRET', 'SITE_KEY', 'SITE_ADDRESS', ...needed ].filter( ( name ) => !found[name] );
	if ( missing.length )
		stop( `Fill in ${ missing.join( ', ' ) } in ${ settingsPath }` );
	return found;
}

function change( name, value )
{
	const text = readFileSync( settingsPath, 'utf8' );
	writeFileSync( settingsPath, text.replace( new RegExp( `^${ name }=.*$`, 'm' ), `${ name }=${ value }` ), { mode: 0o600 } );
}

const newKey = () => randomBytes( 18 ).toString( 'base64url' );
const link = ( { SITE_ADDRESS, SITE_KEY } ) => `https://${ SITE_ADDRESS }/enter#${ SITE_KEY }`;

const openClient = ( found, kind ) => new AwsClient( { accessKeyId: found[`${ kind }_KEY_ID`], secretAccessKey: found[`${ kind }_KEY_SECRET`], service: 's3', region: 'auto' } );

// the bucket's own messages name the bucket
const reason = async ( reply ) => `${ reply.status } ${ ( await reply.text() ).match( /<Code>(\w+)<\/Code>/ )?.[1] ?? '' }`.trim();

function openBucket( found, kind )
{
	const client = openClient( found, kind );
	return async ( key, options ) => {
		const reply = await client.fetch( `${ found.BUCKET_URL }${ key }`, options );
		if ( !reply.ok )
			stop( `The bucket answered ${ await reason( reply ) } to ${ options?.method ?? 'GET' } ${ key }` );
		return reply;
	};
}

const unescape = ( text ) => text.replace( /&(#x?[0-9a-f]+|amp|lt|gt|quot|apos);/gi, ( _, name ) => ( { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'" } )[name]
	?? String.fromCodePoint( Number( name.slice( 1 ).replace( /^x/i, '0x' ) ) ) );

// the md5 of each object by its key, and the folders when a delimiter is given
async function list( bucket, query )
{
	const objects = new Map(), folders = [];
	for ( let next = ''; next !== undefined; )
	{
		const text = await ( await bucket( `?${ new URLSearchParams( { 'list-type': 2, ...query, ...next && { 'continuation-token': next } } ) }` ) ).text();
		for ( const [ , entry ] of text.matchAll( /<Contents>(.*?)<\/Contents>/gs ) )
			objects.set( unescape( entry.match( /<Key>(.*?)<\/Key>/s )[1] ), unescape( entry.match( /<ETag>(.*?)<\/ETag>/s )[1] ).replaceAll( '"', '' ) );
		for ( const [ , folder ] of text.matchAll( /<CommonPrefixes>\s*<Prefix>(.*?)<\/Prefix>/gs ) )
			folders.push( unescape( folder ) );
		next = text.match( /<NextContinuationToken>(.*?)<\/NextContinuationToken>/s )?.[1];
		next &&= unescape( next );
	}
	return { objects, folders };
}

async function releases( bucket )
{
	// index.html is sent last, so a release without it was interrupted
	const { objects } = await list( bucket, { prefix: 'releases/' } );
	return [ ...objects.keys() ].map( ( key ) => key.match( /^releases\/([^/]+)\/index\.html\.br$/ )?.[1] ).filter( Boolean );
}

async function md5( source )
{
	const hash = createHash( 'md5' );
	for await ( const part of source )
		hash.update( part );
	return hash.digest();
}

async function each( items, work )
{
	const left = items.values();
	await Promise.all( Array.from( { length: 8 }, async () => {
		for ( const item of left )
			await work( item );
	} ) );
}

function prepare( content )
{
	const pieces = join( resolve( content ), 'pieces' ), web = join( root, 'build_browser/web' );
	if ( !existsSync( join( pieces, 'files.txt' ) ) )
		stop( `${ pieces } has no files.txt. Run python3 browser/listing.py ${ content }` );
	const listing = readFileSync( join( pieces, 'files.txt' ) );
	const files = listing.toString().trim().split( '\n' ).map( ( line ) => {
		const [ , version, sizes, path ] = line.match( /^([0-9a-f]{16}) \d+ (\S+) (.*)$/ );
		const source = join( pieces, `${ path }.pieces` ), size = statSync( source ).size;
		if ( size !== sizes.split( ',' ).reduce( ( sum, part ) => sum + ( Number( part ) || 0 ), 0 ) )
			stop( `${ source } is not the file that files.txt describes. Run python3 browser/listing.py ${ content }` );
		return { key: `files/${ version }/${ path }.pieces`, source, size };
	} );

	const ahead = join( pieces, 'ahead.pieces' );
	if ( existsSync( ahead ) )
		files.push( { key: `files/${ readFileSync( join( content, 'ahead/order.txt' ), 'utf8' ).slice( 0, 16 ) }/ahead.pieces`, source: ahead, size: statSync( ahead ).size } );

	const parts = [ ...readdirSync( web ).filter( ( name ) => /\.(js|wasm)$/.test( name ) ).map( ( name ) => [ `web/${ name }`, readFileSync( join( web, name ) ) ] ),
		// the home-made map has no pictures
		[ 'files.txt', listing ], ...PICTURES.filter( ( name ) => existsSync( join( pieces, name ) ) ).map( ( name ) => [ name, readFileSync( join( pieces, name ) ) ] ),
		...[ 'isolate.js', 'index.html' ].map( ( name ) => [ name, readFileSync( join( root, 'browser', name ) ) ] ) ];
	const replace = ( text, other ) => {
		const page = parts.at( -1 )[1].toString().split( text );
		if ( page.length !== 2 )
			stop( `browser/index.html no longer has ${ text } in one place, so change prepare() in website/site.mjs` );
		parts.at( -1 )[1] = Buffer.from( page.join( other ) );
	};
	// before the hash, because upload skips a release that is already there
	replace( 'var Module = {', 'var Module = {\n\trooms: true,' );
	const hash = createHash( 'sha256' );
	for ( const [ name, data ] of parts )
		hash.update( `${ name } ${ data.length }\n` ).update( data );
	const id = hash.digest( 'hex' ).slice( 0, 12 );
	// each release has its own program address, so a page that is open during an update keeps its version
	replace( "'web/portal2.js'", `'web/${ id }/portal2.js'` );
	// the game starts the map tools from web/, where the website has nothing
	const game = parts.find( ( part ) => part[0] === 'web/portal2.js' ), tools = game[1].toString().split( 'web/maptools.js' );
	if ( tools.length !== 2 )
		stop( 'browser/maptools/processes.js no longer starts web/maptools.js in one place, so change prepare() in website/site.mjs' );
	game[1] = Buffer.from( tools.join( `web/${ id }/maptools.js` ) );
	const compress = () => parts.map( ( [ name, data ] ) => ( { key: `releases/${ id }/${ name }.br`, data: brotliCompressSync( data, { params: { [constants.BROTLI_PARAM_SIZE_HINT]: data.length } } ) } ) );
	return { id, files, compress };
}

const megabytes = ( parts ) => `${ ( parts.reduce( ( sum, { size, data } ) => sum + ( size ?? data.length ), 0 ) / 1e6 ).toFixed( 1 ) } MB`;

async function upload( { id, files, compress } )
{
	const bucket = openBucket( settings( 'WRITE_KEY_ID', 'WRITE_KEY_SECRET' ), 'WRITE' );
	const { objects, folders } = await list( bucket, { delimiter: '/' } );
	if ( objects.size || folders.some( ( name ) => name !== 'files/' && name !== 'releases/' && name !== 'test-assets/' ) )
		stop( 'This bucket holds something else, so nothing was sent. Use a new, empty bucket' );

	const there = ( await list( bucket, { prefix: 'files/' } ) ).objects;
	const put = async ( { key, source, data } ) => {
		const digest = await md5( source ? createReadStream( source ) : [ data ] );
		if ( there.get( key ) === digest.toString( 'hex' ) )
			return false;
		await bucket( `/${ key.split( '/' ).map( encodeURIComponent ).join( '/' ) }`, {
			method: 'PUT', body: source ? await openAsBlob( source ) : data, headers: { 'Content-MD5': digest.toString( 'base64' ), 'Content-Type': 'application/octet-stream' } } );
		return true;
	};
	let done = 0, sent = 0;
	await each( files, async ( file ) => {
		if ( await put( file ) )
			sent++;
		if ( ++done % 100 === 0 || done === files.length )
			console.log( `${ done } of ${ files.length } game files checked, ${ sent } sent` );
	} );
	// about a minute for the program
	if ( !( await releases( bucket ) ).includes( id ) )
		for ( const part of compress() )
			await put( part );
	console.log( `Sent release ${ id }. The website shows it after: node website/site.mjs live ${ id }` );
}

async function testBucket()
{
	const found = settings( 'WRITE_KEY_ID', 'WRITE_KEY_SECRET' ), writer = openClient( found, 'WRITE' ), reader = openClient( found, 'READ' );
	const address = `${ found.BUCKET_URL }/test-${ randomBytes( 8 ).toString( 'hex' ) }.txt`, text = 'This is only a test. '.repeat( 100 );
	const problems = [];
	const expect = ( name, right ) => {
		console.log( `${ right ? 'yes' : 'NO ' }  ${ name }` );
		if ( !right )
			problems.push( name );
	};
	const put = await writer.fetch( address, { method: 'PUT', body: text, headers: { 'Content-MD5': createHash( 'md5' ).update( text ).digest( 'base64' ), 'Content-Type': 'text/plain' } } );
	if ( !put.ok )
		stop( `The bucket refused the test file: ${ await reason( put ) }` );
	try
	{
		const listed = await writer.fetch( `${ found.BUCKET_URL }?list-type=2` );
		expect( 'the key for uploads can list the bucket', listed.ok && ( await listed.text() ).includes( address.split( '/' ).at( -1 ) ) );
		const whole = await reader.fetch( address );
		expect( "the website's key can read the file", whole.ok && await whole.text() === text );
		const part = await reader.fetch( address, { headers: { Range: 'bytes=100-199' } } );
		expect( 'and a part of it', part.status === 206 && await part.text() === text.slice( 100, 200 ) );
		expect( 'the file does not open without a key', !( await fetch( address ) ).ok );
		if ( found.READ_KEY_ID === found.WRITE_KEY_ID )
			console.log( 'note the website gets a key that can also write, because there is only one' );
		else
			expect( "the website's key cannot write", !( await reader.fetch( address, { method: 'PUT', body: text } ) ).ok );
	}
	finally
	{
		const gone = await writer.fetch( address, { method: 'DELETE' } );
		expect( 'the test file is deleted', gone.ok && !( await reader.fetch( address ) ).ok );
	}
	if ( problems.length )
		stop( 'The bucket is not ready' );
	console.log( 'The bucket is ready' );
}

async function live( id, found )
{
	if ( !( await releases( openBucket( found, 'READ' ) ) ).includes( id ) )
		stop( `The bucket has no release ${ id }` );
	// only what the website needs. the credentials that can write stay on this computer
	const folder = mkdtempSync( join( tmpdir(), 'portal2-site-' ) );
	let status;
	try
	{
		const secrets = join( folder, 'secrets.json' );
		writeFileSync( secrets, JSON.stringify( Object.fromEntries( [ 'SITE_KEY', 'BUCKET_URL', 'READ_KEY_ID', 'READ_KEY_SECRET' ].map( ( name ) => [ name, found[name] ] ) ) ), { mode: 0o600 } );
		( { status } = spawnSync( 'npx', [ 'wrangler', 'deploy', '--domain', found.SITE_ADDRESS, '--var', `RELEASE:${ id }`, ...found.DIRECT_LINKS ? [ '--var', 'DIRECT_LINKS:yes' ] : [], '--secrets-file', secrets, '--message', `release ${ id }` ], { cwd: import.meta.dirname, stdio: 'inherit' } ) );
	}
	finally
	{
		rmSync( folder, { recursive: true } );
	}
	if ( status !== 0 )
		stop( 'The website did not change' );
	change( 'RELEASE', id );
}

const [ command, argument ] = process.argv.slice( 2 );
if ( command === 'setup' && argument )
{
	if ( existsSync( settingsPath ) )
		stop( `${ settingsPath } already exists` );
	writeFileSync( settingsPath, `# Keep this file private. Git ignores it.

SITE_ADDRESS=${ argument }

# the new bucket: https://ACCOUNT_ID.r2.cloudflarestorage.com/BUCKET_NAME
BUCKET_URL=

# a token for that bucket with Object Read only. the website uses it. without one, it gets the other token
READ_KEY_ID=
READ_KEY_SECRET=

# a token for that bucket with Object Read & Write. only uploads from this computer use it
WRITE_KEY_ID=
WRITE_KEY_SECRET=

# the key in the link for friends
SITE_KEY=${ newKey() }

# yes sends browsers to the bucket for game files. it needs a CORS rule on the bucket, and takes effect with the next live
DIRECT_LINKS=

# the release on the website. site.mjs writes this
RELEASE=
`, { mode: 0o600 } );
	console.log( `Fill in ${ settingsPath }` );
}
else if ( command === 'test-bucket' )
	await testBucket();
else if ( command === 'check' && argument )
{
	const { id, files, compress } = prepare( argument ), release = compress();
	console.log( `Release ${ id }\n${ files.length } game files, ${ megabytes( files ) }\n${ release.length } files of the page and program, ${ megabytes( release ) }` );
}
else if ( command === 'upload' && argument )
	await upload( prepare( argument ) );
else if ( command === 'releases' )
{
	const found = settings();
	for ( const id of await releases( openBucket( found, 'READ' ) ) )
		console.log( id === found.RELEASE ? `${ id } (on the website)` : id );
}
else if ( command === 'live' && argument )
{
	const found = settings();
	await live( argument, found );
	console.log( `https://${ found.SITE_ADDRESS } now has release ${ argument }` );
}
else if ( command === 'link' )
	console.log( link( settings() ) );
else if ( command === 'new-key' )
{
	const found = settings();
	if ( !found.RELEASE )
		stop( 'The website has no release yet' );
	found.SITE_KEY = newKey();
	await live( found.RELEASE, found );
	change( 'SITE_KEY', found.SITE_KEY );
	console.log( `The new link: ${ link( found ) }` );
}
else
	stop( HELP );
