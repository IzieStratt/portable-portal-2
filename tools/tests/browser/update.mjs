// Changes settings in an older build and checks that this one takes them over once, and that later changes win:
//   node tools/tests/browser/update.mjs OLD [CONTENT] [MAP]
// OLD is a checkout of the older version with its build in build_browser/web.
import { mkdtempSync, rmSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ old, content = join( root, 'build_browser/home' ), map ] = process.argv.slice( 2 );
const { start: startOld } = await import( pathToFileURL( resolve( old, 'tools/tests/browser/game.mjs' ) ) );
const profile = mkdtempSync( join( root, 'build_browser/profile-' ) );
let game, port, failed = 0;

function check( name, passed, detail = '' )
{
	failed += !passed;
	console.log( passed ? 'ok  ' : 'FAIL', name, detail );
}

// storage belongs to an address, so every start uses the same port
async function open( begin )
{
	game = await begin( resolve( content ), { verbose: false, profile, port, map } );
	port = game.port;
	await game.waitFor( /^Redownloading all lightmaps/, 600 );
	await sleep( 4000 );
}

async function close()
{
	await sleep( 5000 );
	await game.close();
	await sleep( 2000 );
}

async function ask( command, pattern )
{
	const from = game.lines.length;
	await game.command( command );
	return game.waitFor( pattern, 20, from );
}

const settings = async () => [ ( await ask( 'sensitivity', /^"sensitivity" = / ) ).match( /= "(.*?)"/ )[1], /say moved/.test( await ask( 'bind k', /^"k"/ ) ) ].join();

try
{
	await open( startOld );
	check( 'the settings differ at first', await settings() === '3,false' );
	await game.command( 'sensitivity 7.5; bind k "say moved"; host_writeconfig' );
	await close();
	await open( start );
	check( 'the new version has them', await settings() === '7.5,true' );
	await game.command( 'sensitivity 4.5' );
	await close();
	await open( start );
	check( 'a later change wins', await settings() === '4.5,true' );
}
catch ( error )
{
	check( 'ran', false, `${ error.stack }\n${ game?.lines.slice( -10 ).join( '\n' ) }` );
}
await game?.close();
rmSync( profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 } );
process.exit( failed ? 1 : 0 );
