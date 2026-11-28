/**
 * LINK-26: the seam between the always-loaded agent mirror and the lazy PEER
 * row chunk. The PEER store (b2b-peer.svelte.ts, loaded with the row) registers
 * its mirror reader here, so `link_session.peer` costs the main bundle a few
 * lines and still reports honestly when the row is not mounted.
 */

let _reader: (() => Record<string, unknown>) | null = null;

export function registerPeerMirror(reader: () => Record<string, unknown>): () => void {
	_reader = reader;
	return () => {
		if (_reader === reader) _reader = null;
	};
}

/** `link_session.peer`: the PEER row's state, or why there is none. */
export function readPeerMirror(): Record<string, unknown> {
	if (_reader !== null) return _reader();
	return {
		live: false,
		reason: 'not_started',
		reason_text: 'The PEER row is not mounted (Link is off on this laptop).',
		decks: []
	};
}
