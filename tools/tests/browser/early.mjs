// Clicks while the page's script is still on its way, and checks that the game has the mouse once it has loaded:
//   node tools/tests/browser/early.mjs [CONTENT] [MAP]
import { createServer, request } from 'node:http';
import { join } from 'node:path';
import { open, root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/home' ), map = 'e2e_hall' ] = process.argv.slice( 2 );
const other = await start( content, { verbose: false, map: '' } );
// passes everything on, but holds the page back for three seconds before its first script
const slow = createServer( ( incoming, answer ) => {
	const { url: path, method, headers } = incoming;
	incoming.pipe( request( { host: '127.0.0.1', port: other.port, path, method, headers }, async ( from ) => {
		if ( !path.startsWith( '/?' ) )
		{
			answer.writeHead( from.statusCode, from.headers );
			from.pipe( answer );
			return;
		}
		const text = Buffer.concat( await from.toArray() ).toString(), at = text.indexOf( '<script>' );
		delete from.headers['content-length'];
		answer.writeHead( 200, from.headers );
		answer.write( text.slice( 0, at ) );
		await sleep( 3000 );
		answer.end( text.slice( at ) );
	} ) );
} );
await new Promise( ( done ) => slow.listen( 0, '127.0.0.1', done ) );
const lines = [];
const page = await open( 'about:blank', { onLine: ( line ) => lines.push( line ) } );
await page.send( 'Page.navigate', { url: `http://127.0.0.1:${ slow.address().port }/?${ new URLSearchParams( { map } ) }` } );
await sleep( 1500 );
const early = await page.evaluate( `!!document.getElementById( 'canvas' ) && typeof capture === 'undefined'` );
for ( const type of [ 'mousePressed', 'mouseReleased' ] )
	await page.send( 'Input.dispatchMouseEvent', { type, x: 640, y: 360, button: 'left', clickCount: 1 } );
for ( const end = Date.now() + 600000; Date.now() < end && !lines.some( ( line ) => /^Redownloading all lightmaps/.test( line ) ); )
	await sleep( 100 );
await sleep( 8000 );
const captured = await page.evaluate( 'captured()' );
console.log( early ? 'ok  ' : 'FAIL', 'the click came before the script' );
console.log( captured ? 'ok  ' : 'FAIL', 'the game has the mouse after loading' );
await page.close();
await other.close();
process.exit( early && captured ? 0 : 1 );
