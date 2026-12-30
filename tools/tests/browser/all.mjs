// Runs the tests that need no real graphics card, one after another, and prints the last lines of each one that fails:
//   node tools/tests/browser/all.mjs [--old OLD] [NAME...]
// OLD is a checkout of an older version with its build, which the update test needs.
import { execFileSync, spawnSync } from 'node:child_process';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import { root } from './chrome.mjs';

const { values: { old }, positionals } = parseArgs( { options: { old: { type: 'string' } }, allowPositionals: true } );
const retail = join( root, 'build_browser/retail' );
// software draws a retail level at about 5 frames a second
const linux = process.platform === 'linux', slow = linux ? { PAGE_SLOWER: '2' } : {};
const tests = {
	early: {}, sound: {}, walk: {}, quit: {}, kept: {}, clipboard: {},
	saves: {},
	update: { args: [ old ] },
	// half of its pages must be more than the page's smallest picture, 256 pixels high
	video: { args: [ retail, 'sp_a2_laser_stairs' ], env: linux ? { ...slow, PAGE_PIXELS: '0.75' } : {} },
	controller: { args: [ retail ], env: slow },
};
const unknown = positionals.filter( ( name ) => !tests[name] );
if ( unknown.length )
	throw new Error( `no test named ${ unknown }` );
const git = ( ...args ) => execFileSync( 'git', [ '-C', root, ...args ], { encoding: 'utf8' } ).trim();
console.log( `commit ${ git( 'rev-parse', '--short', 'HEAD' ) }${ git( 'status', '--porcelain', '-uno' ) && ' with local changes' }` );
const begun = Date.now(), failed = [];
for ( const name of positionals.length ? positionals : Object.keys( tests ) )
{
	const { args = [], env } = tests[name], from = Date.now();
	if ( name === 'update' && !old )
	{
		console.log( 'not run  update, which needs --old' );
		failed.push( name );
		continue;
	}
	const { status, stdout, stderr } = spawnSync( process.execPath, [ join( import.meta.dirname, `${ name }.mjs` ), ...args ],
		{ encoding: 'utf8', env: { ...process.env, ...env }, timeout: 600000, maxBuffer: 1 << 28 } );
	console.log( `${ status === 0 ? 'passed  ' : 'FAILED  ' } ${ name }, ${ Math.round( ( Date.now() - from ) / 1000 ) } s` );
	if ( status !== 0 )
	{
		failed.push( name );
		console.log( `${ stdout }${ stderr }`.trim().split( '\n' ).slice( -25 ).map( ( line ) => `    ${ line }` ).join( '\n' ) );
	}
}
console.log( `${ failed.length ? `failed: ${ failed.join( ', ' ) }` : 'all passed' }, ${ ( ( Date.now() - begun ) / 60000 ).toFixed( 1 ) } minutes` );
process.exit( failed.length ? 1 : 0 );
