// Copies, cuts and pastes between the game's console and the browser's clipboard, with ctrl and with cmd:
//   node tools/tests/browser/clipboard.mjs [CONTENT]
import { join } from 'node:path';
import { root, sleep } from './chrome.mjs';
import { start } from './game.mjs';

const [ content = join( root, 'build_browser/home' ) ] = process.argv.slice( 2 );
const game = await start( content, { verbose: false } );
let failed = 0;
function check( name, passed, detail = '' )
{
	failed |= !passed;
	console.log( `${ passed ? 'ok  ' : 'FAIL' } ${ name } ${ detail }` );
}
async function key( name, code, windowsVirtualKeyCode, extra = {} )
{
	for ( const type of [ 'keyDown', 'keyUp' ] )
	{
		await game.send( 'Input.dispatchKeyEvent', { type, key: name, code, windowsVirtualKeyCode, ...extra, ...( type === 'keyUp' && { text: undefined, commands: undefined } ) } );
		await sleep( 150 );
	}
}
// a real keyboard's shortcuts reach the page's editing commands through the system, which this connection skips
async function shortcut( letter, { ctrl } )
{
	const [ modifier, code, number, modifiers ] = ctrl ? [ 'Control', 'ControlLeft', 17, 2 ] : [ 'Meta', 'MetaLeft', 91, 4 ];
	await game.send( 'Input.dispatchKeyEvent', { type: 'keyDown', key: modifier, code, windowsVirtualKeyCode: number, modifiers } );
	await sleep( 100 );
	await key( letter, `Key${ letter.toUpperCase() }`, letter.toUpperCase().charCodeAt( 0 ), { modifiers, commands: letter === 'v' ? [ 'paste' ] : undefined } );
	await game.send( 'Input.dispatchKeyEvent', { type: 'keyUp', key: modifier, code, windowsVirtualKeyCode: number } );
	await sleep( 300 );
}
const put = ( text ) => game.evaluate( `navigator.clipboard.writeText( ${ JSON.stringify( text ) } )` );
const get = () => game.evaluate( 'navigator.clipboard.readText()' );

try
{
	await game.waitFor( /^STATS/ );
	await sleep( 3000 );
	await game.send( 'Browser.grantPermissions', { origin: `http://127.0.0.1:${ game.port }`, permissions: [ 'clipboardReadWrite', 'clipboardSanitizedWrite' ] }, '' );
	// off at first in a retail build
	await game.command( 'con_enable 1; toggleconsole' );
	await sleep( 2000 );
	for ( const [ name, how ] of [ [ 'ctrl', { ctrl: true } ], [ 'cmd', {} ] ] )
	{
		const from = game.lines.length;
		await put( `echo pasted with ${ name }` );
		await shortcut( 'v', how );
		await key( 'Enter', 'Enter', 13, { text: '\r' } );
		check( `${ name } V pastes`, await game.waitFor( new RegExp( `^pasted with ${ name }` ), 10, from ).catch( () => false ) );
		const text = `echo two "words" ${ name } é`;
		await put( text );
		await shortcut( 'v', how );
		for ( const [ letter, does ] of [ [ 'c', 'copies' ], [ 'x', 'cuts' ] ] )
		{
			await put( 'before' );
			await shortcut( 'a', how );
			await shortcut( letter, how );
			const found = await get();
			check( `${ name } ${ letter.toUpperCase() } ${ does }`, found === text, found );
		}
		// the box is empty now, and a letter goes in without a shortcut
		await put( 'cho typed after cutting' );
		await key( 'e', 'KeyE', 69, { text: 'e' } );
		await shortcut( 'v', how );
		await key( 'Enter', 'Enter', 13, { text: '\r' } );
		check( `${ name }: typing still works`, await game.waitFor( /^typed after cutting/, 10, from ).catch( () => false ) );
	}
	const errors = game.lines.filter( ( line ) => /^(EXCEPTION|LOG|Aborted)|NotAllowedError/.test( line ) );
	check( 'no errors', !errors.length, errors.slice( 0, 3 ).join( ' | ' ) );
}
catch ( error )
{
	check( 'finished', false, `${ error }\n${ game.lines.slice( -8 ).join( '\n' ) }` );
}
await game.close();
process.exit( failed );
