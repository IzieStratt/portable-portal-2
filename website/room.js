import { DurableObject } from 'cloudflare:workers';

// passes game packets between the host and the guest of one room, and stores nothing
export class Room extends DurableObject
{
	async fetch( request )
	{
		const { searchParams } = new URL( request.url );
		const player = searchParams.get( 'player' ) === 'host' ? 'host' : 'guest', id = searchParams.get( 'id' );
		const [ ours, theirs ] = Object.values( new WebSocketPair() );
		const before = this.ctx.getWebSockets( player ).find( isOpen );
		if ( before && before.deserializeAttachment() !== id )
		{
			// a page cannot read why an answer without a socket failed
			ours.accept();
			ours.close( 4000, `This room already has a ${ player }` );
		}
		else
		{
			before?.close( 4001, 'This player joined again' );
			this.ctx.acceptWebSocket( ours, [ player ] );
			ours.serializeAttachment( id );
		}
		return new Response( null, { status: 101, webSocket: theirs } );
	}

	webSocketMessage( from, message )
	{
		for ( const socket of this.ctx.getWebSockets() )
			if ( socket !== from && isOpen( socket ) )
				socket.send( message );
	}
}

const isOpen = ( socket ) => socket.readyState === WebSocket.OPEN;
