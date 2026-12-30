// Starts the pinned Chrome without a window, silent, with a profile of its own that is deleted afterwards, unless the caller
// keeps one.
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdtempSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';

export const root = resolve( import.meta.dirname, '../../..' );
const linux = process.platform === 'linux';
const binary = join( root, 'build_browser/toolchain/chrome', linux ? 'chrome' : 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing' );
// a linux machine without a graphics card draws in software, and its containers lack chrome's sandbox
const extra = linux ? [ '--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist' ] : [];

// software fills a small picture fast enough for these tests. the page keeps its size, and each of its units gets fewer pixels
export const pixels = Number( process.env.PAGE_PIXELS ?? ( linux ? 0.25 : 1 ) );

// every wait and time limit is this many times longer
export const slower = Number( process.env.PAGE_SLOWER ?? 1 );

export const sleep = ( ms ) => new Promise( ( done ) => setTimeout( done, ms * slower ) );

// chrome would move the mac's real pointer whenever a page takes the mouse, and use its real clipboard
function shims()
{
	const library = join( root, 'build_browser/shims.dylib' );
	if ( !existsSync( library ) )
	{
		const unfinished = `${ library }.${ process.pid }`;
		execFileSync( 'clang', [ '-dynamiclib', '-framework', 'ApplicationServices', '-framework', 'AppKit', '-o', unfinished,
			...[ 'pointershim.c', 'pasteboardshim.c' ].map( ( name ) => join( root, 'tools/tests/shim', name ) ) ] );
		renameSync( unfinished, library );
	}
	return { DYLD_INSERT_LIBRARIES: library };
}

export async function open( url, { width = 1280, height = 720, scale = 1, onLine = console.log, profile: kept, before } = {} )
{
	scale *= pixels;
	const profile = kept ?? mkdtempSync( join( root, 'build_browser/profile-' ) );
	const chrome = spawn( binary, [ ...extra, '--headless=new', '--mute-audio', '--no-first-run', '--no-default-browser-check',
		'--disable-background-networking', '--use-mock-keychain', '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1',
		'--enable-precise-memory-info', `--user-data-dir=${ profile }`, `--window-size=${ width },${ height }`, `--screen-info={2560x1440 devicePixelRatio=${ Math.max( scale, 0.5 ) }}`, 'about:blank' ],
		{ stdio: [ 'ignore', 'ignore', 'pipe' ], env: { ...process.env, ...( process.platform === 'darwin' && shims() ) } } );
	const close = async () => {
		const ended = new Promise( ( done ) => chrome.once( 'exit', done ) );
		if ( chrome.exitCode === null )
		{
			chrome.kill();
			await ended;
		}
		if ( !kept )
			rmSync( profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 } );
	};
	process.once( 'exit', () => chrome.kill() );
	for ( const signal of [ 'SIGINT', 'SIGTERM' ] )
		process.once( signal, () => close().then( () => process.exit( 1 ) ) );
	const address = await new Promise( ( done, fail ) => {
		let text = '';
		chrome.stderr.on( 'data', ( data ) => {
			text += data;
			const found = text.match( /listening on (ws:\S+)/ );
			if ( found )
				done( found[1] );
		} );
		chrome.once( 'exit', () => fail( new Error( `Chrome stopped: ${ text }` ) ) );
	} );

	const socket = new WebSocket( address );
	await new Promise( ( done, fail ) => { socket.onopen = done; socket.onerror = fail; } );
	let last = 0, session;
	const waiting = new Map();
	const lost = ( { code, reason } = {} ) => new Error( `the connection to Chrome closed, ${ code ?? 'earlier' } ${ reason ?? '' }` );
	const send = ( method, params = {}, sessionId = session ) => new Promise( ( done, fail ) => {
		if ( socket.readyState !== WebSocket.OPEN )
			return fail( lost() );
		waiting.set( ++last, { done, fail } );
		socket.send( JSON.stringify( { id: last, method, params, sessionId: sessionId || undefined } ) );
	} );
	socket.onclose = ( event ) => {
		// close() ends chrome itself, and nobody waits for an answer then
		if ( !chrome.killed )
			waiting.forEach( ( { fail } ) => fail( lost( event ) ) );
		waiting.clear();
	};
	socket.onmessage = ( { data } ) => {
		const { id, result, error, method, params } = JSON.parse( data );
		if ( id )
		{
			const { done, fail } = waiting.get( id );
			waiting.delete( id );
			error ? fail( new Error( error.message ) ) : done( result );
		}
		else if ( method === 'Runtime.consoleAPICalled' )
			onLine( params.args.map( ( arg ) => arg.value ?? arg.description ).join( ' ' ) );
		else if ( method === 'Runtime.exceptionThrown' )
			onLine( `EXCEPTION ${ params.exceptionDetails.exception?.description ?? params.exceptionDetails.text }` );
		else if ( method === 'Log.entryAdded' )
			onLine( `LOG ${ params.entry.text } ${ params.entry.url ?? '' }` );
		else if ( method === 'Target.attachedToTarget' && session )
		{
			for ( const wanted of [ 'Runtime.enable', 'Runtime.runIfWaitingForDebugger' ] )
				send( wanted, {}, params.sessionId ).catch( () => {} );
		}
	};
	const { targetInfos } = await send( 'Target.getTargets' );
	( { sessionId: session } = await send( 'Target.attachToTarget',
		{ targetId: targetInfos.find( ( target ) => target.type === 'page' ).targetId, flatten: true } ) );
	await send( 'Runtime.enable' );
	await send( 'Log.enable' );
	await send( 'Page.enable' );
	// without focus a page cannot capture the mouse
	await send( 'Page.bringToFront' );
	await send( 'Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: scale, mobile: false } );
	if ( before )
		await send( 'Page.addScriptToEvaluateOnNewDocument', { source: before } );
	await send( 'Page.navigate', { url } );

	return {
		send, close, pid: chrome.pid,
		async evaluate( expression )
		{
			const { result, exceptionDetails } = await send( 'Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true } );
			if ( exceptionDetails )
				throw new Error( exceptionDetails.exception?.description ?? exceptionDetails.text );
			return result.value;
		},
		async screenshot( path )
		{
			writeFileSync( path, Buffer.from( ( await send( 'Page.captureScreenshot', { format: 'png' } ) ).data, 'base64' ) );
		},
	};
}
