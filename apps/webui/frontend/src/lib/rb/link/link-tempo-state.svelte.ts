/**
 * Ableton Link tempo sync (LINK-10, LINK-11), shared state: the view the LINK
 * button and the B2B turn read. A leaf, so code inside the lazy Link chunk
 * (`link-turn.svelte.ts`) reads it without importing `link-tempo.svelte.ts`,
 * whose engine watch reaches the Link facade (`link-session-lazy.ts`).
 */
export interface LinkTempoView {
	available: boolean;
	enabled: boolean;
	connected: boolean;
	peers: number | null;
	session_bpm: number | null;
	/** What the last poll did: follow, lead, or idle. */
	last_step: 'idle' | 'follow' | 'lead' | null;
	error: string | null;
}

export const linkTempo = $state<Omit<LinkTempoView, 'available'>>({
	enabled: false,
	connected: false,
	peers: null,
	session_bpm: null,
	last_step: null,
	error: null
});
