// Quits the game, looks for the black page, starts the game again with a key and checks that a setting lasted:
//   node tools/tests/browser/quit.mjs [CONTENT] [MAP]
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/home' ), map ] = process.argv.slice( 2 );
const game = await start( content, { verbose: false, map } );
let failed = 0;

function check( name, passed, detail = '' )
{
	failed += !passed;
	console.log( passed ? 'ok  ' : 'FAIL', name, detail );
}

async function sensitivity()
{
	const from = game.lines.length;
	await game.command( 'sensitivity' );
	return ( await game.waitFor( /^"sensitivity" = /, 20, from ) ).match( /= "(.*?)"/ )[1];
}

// after quitting, the page loads again without the game's script
const closed = () => game.evaluate( `document.readyState === 'complete' && ![ ...document.scripts ].some( ( script ) => script.src.includes( 'portal2' ) )` ).catch( () => false );

try
{
	await game.waitFor( /^Redownloading all lightmaps/, 600 );
	await sleep( 5000 );
	check( 'the setting differs at first', await sensitivity() !== '7' );
	await game.command( 'sensitivity 7' );
	await game.command( 'quit' );
	for ( const end = Date.now() + 60000; Date.now() < end && !await closed(); )
		await sleep( 100 );
	check( 'the page is black after quitting', await closed() && await game.evaluate( `document.body.innerText.trim() === ''` ) );
	const from = game.lines.length;
	for ( const type of [ 'keyDown', 'keyUp' ] )
		await game.send( 'Input.dispatchKeyEvent', { type, key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 } );
	await game.waitFor( /^Redownloading all lightmaps/, 600, from );
	await sleep( 5000 );
	check( 'a key starts the game again with the setting', await sensitivity() === '7' );
	const error = game.lines.find( ( line ) => /^(EXCEPTION|Aborted|LOG )/.test( line ) );
	check( 'no errors', !error, error );
}
catch ( error )
{
	check( 'ran', false, `${ error.stack }\n${ game.lines.slice( -10 ).join( '\n' ) }` );
}
await game.close();
process.exit( failed ? 1 : 0 );
