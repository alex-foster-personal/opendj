/**
 * LINK-20..22: the typed dispatcher commands the B2B Link UI sends. Each one is
 * also reachable over HTTP and `opendj` through the same dispatcher (parity).
 */
import type { DeckId } from '$lib/player/constants';
import type { LinkRole } from '$lib/rb/link/link-session-state.svelte';

export type LinkPanelCommand =
	| { type: 'link_tempo'; enabled: boolean }
	| { type: 'link_role'; role: LinkRole }
	| { type: 'link_session'; enabled: boolean }
	| { type: 'link_arm'; deck: 1 | 2 | 3 | 4; armed: boolean }
	/** LINK-40: a session tempo step on the held master deck (the fader's own `tempo` command). */
	| { type: 'tempo'; deck: DeckId; ratio: number };
