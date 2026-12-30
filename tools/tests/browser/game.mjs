// Serves a folder of game files, opens the browser build in a hidden Chrome and drives it.
import { execFileSync, spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { createInterface } from 'node:readline';
import { join } from 'node:path';
import { open, root, sleep, slower } from './chrome.mjs';

const freePort = () => new Promise( ( done ) => {
	const server = createServer().listen( 0, '127.0.0.1', () => {
		const { port } = server.address();
		server.close( () => done( port ) );
	} );
} );

export async function start( content, { args, map = 'e2e_hall', width = 1280, height = 720, scale = 1, verbose = true, profile, port, before, room } = {} )
{
	port ??= await freePort();
	const server = spawn( 'python3', [ join( root, 'browser/serve.py' ), content, '--port', port ], { stdio: [ 'ignore', 'pipe', 'inherit' ] } );
	const downloads = { requests: 0, bytes: 0, list: [] };
	createInterface( server.stdout ).on( 'line', ( line ) => {
		const [ method, , bytes, first, ...path ] = line.split( ' ' );
		downloads.requests += method === 'GET';
		downloads.bytes += Number( bytes );
		if ( method === 'GET' )
			downloads.list.push( { key: `${ first } ${ path.join( ' ' ) }`, bytes: Number( bytes ) } );
	} );
	process.once( 'exit', () => server.kill() );
	// the first start for a folder reads every file in it
	while ( !await fetch( `http://127.0.0.1:${ port }/`, { method: 'HEAD' } ).catch( () => {} ) )
		await sleep( 100 );
	const lines = [];
	const query = new URLSearchParams( { ...( args && { args } ), ...( room && { room } ), map } );
	const begun = Date.now();
	const chrome = await open( `http://127.0.0.1:${ port }/?${ query }`, { width, height, scale, profile, before, onLine( line ) {
		lines.push( line );
		if ( verbose )
			console.log( line );
	} } );
	const click = async () => {
		for ( const type of [ 'mousePressed', 'mouseReleased' ] )
			await chrome.send( 'Input.dispatchMouseEvent', { type, x: width / 2, y: height / 2, button: 'left', clickCount: 1 } );
	};
	// browsers want one click before a page plays sound and takes the mouse
	async function play()
	{
		// a click before the first paint goes nowhere
		while ( !await chrome.evaluate( `document.readyState === 'complete' && navigator.userActivation.isActive` ) )
		{
			await click();
			await sleep( 50 );
		}
	}
	await play();
	return {
		...chrome, play, port, lines, downloads, begun,
		async waitFor( pattern, seconds = 120, from = 0 )
		{
			for ( const end = Date.now() + seconds * 1000 * slower; Date.now() < end; await sleep( 100 ) )
			{
				const found = lines.slice( from ).find( ( line ) => pattern.test( line ) );
				if ( found )
					return found;
				const failure = lines.find( ( line ) => /^(EXCEPTION|Aborted)/.test( line ) );
				if ( failure )
					throw new Error( failure );
			}
			throw new Error( `no line matched ${ pattern }` );
		},
		command: ( text ) => chrome.evaluate( `Module.ccall( 'Page_Command', null, [ 'string' ], [ ${ JSON.stringify( text ) } ] )` ),
		async memory( name )
		{
			const { processInfo } = await chrome.send( 'SystemInfo.getProcessInfo', {}, '' );
			for ( const { type, id } of processInfo.filter( ( { type } ) => type === 'GPU' || type === 'renderer' ) )
				console.log( `memory ${ name }, ${ type }: ${ execFileSync( 'footprint', [ '-p', id ], { encoding: 'utf8' } ).match( /Footprint: (.*?)\(/ )?.[1] }` );
		},
		async close()
		{
			await chrome.close();
			server.kill();
		},
	};
}
