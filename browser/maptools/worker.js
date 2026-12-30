// the worker that a map tool runs in. its first message says what to run
if ( !ENVIRONMENT_IS_PTHREAD )
{
	const started = new Promise( ( done ) => {
		addEventListener( 'message', ( { data } ) => data.start && done( data ) );
	} );
	Module.arguments = [];
	Module.print = Module.printErr = ( text ) => postMessage( { output: `${ text }\n` } );
	Module.onAbort = ( reason ) => {
		postMessage( { output: `${ reason }\n${ new Error().stack }\n` } );
		postMessage( { code: 1 } );
	};
	Module.preRun = () => {
		addRunDependency( 'start' );
		started.then( ( { args, files, list } ) => {
			Module.files = list;
			Module.saveTimes = '';
			Module.given = files;
			Module.arguments.push( ...args );
			removeRunDependency( 'start' );
		} );
	};
}
