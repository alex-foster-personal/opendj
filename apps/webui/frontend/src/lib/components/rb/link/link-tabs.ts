/**
 * B2BNEAR-01..04, B2BDEMO-06: pure view rules for the B2B LINK panel's two tabs (no Svelte,
 * no fetch), so node unit tests cover them.
 *
 * - Link tab: Ableton Link only. Its readouts come from ONE source, the engine's Link state
 *   (`linkFacts`): the page's own poll while this page has joined, else the engine watch.
 *   Link exposes a peer COUNT, never names, so nothing here names a Link peer.
 * - B2B partner tab: the Open DJ partner (pairing, nearby, the B2B session).
 * - Their decks tab (B2BDECKS-01): the partner's decks, read-only. Never a default: it is
 *   opened by a click or `showTab('decks')`, then remembered like the other two.
 */

export type LinkPanelTab = 'link' | 'b2b' | 'decks';
export const TAB_STORAGE_KEY = 'opendj.linkPanel.tab';

/** B2B partner when paired or in a session, else the tab last used on this machine, else Link. */
export function defaultTab(
	state: { paired: boolean; inSession: boolean },
	remembered: LinkPanelTab | null
): LinkPanelTab {
	if (state.paired || state.inSession) return 'b2b';
	return remembered ?? 'link';
}

export function parseTab(raw: string | null): LinkPanelTab | null {
	return raw === 'link' || raw === 'b2b' || raw === 'decks' ? raw : null;
}

/** The last-used tab, per machine; null when storage is blocked or empty (never fatal). */
export function readRememberedTab(storage: Pick<Storage, 'getItem'> | null): LinkPanelTab | null {
	try {
		return parseTab(storage?.getItem(TAB_STORAGE_KEY) ?? null);
	} catch {
		return null;
	}
}

export function rememberTab(storage: Pick<Storage, 'setItem'> | null, tab: LinkPanelTab): boolean {
	try {
		storage?.setItem(TAB_STORAGE_KEY, tab);
		return storage !== null;
	} catch {
		return false;
	}
}

// ----- Link facts: one source per fact ------------------------------------------------

export interface LinkSessionFacts {
	enabled: boolean;
	connected: boolean;
	peers: number;
	engineLink: { enabled: boolean; connected: boolean; peers: number | null } | null;
}

export interface LinkFacts {
	/** Link is on in this laptop's engine (Carabiner joined). */
	on: boolean;
	connected: boolean;
	/** Other Link apps in the session, not counting this laptop; null = unknown. */
	peers: number | null;
	/** Where the fact was read, for the hover title. */
	source: 'page session' | 'engine watch' | 'none';
}

/** The engine's Link state: the page's poll while joined (it reads the engine), else the engine watch. */
export function linkFacts(view: LinkSessionFacts): LinkFacts {
	if (view.enabled)
		return {
			on: true,
			connected: view.connected,
			peers: view.connected ? view.peers : null,
			source: 'page session'
		};
	if (view.engineLink !== null) {
		const e = view.engineLink;
		return {
			on: e.enabled,
			connected: e.connected,
			peers: e.connected ? e.peers : null,
			source: 'engine watch'
		};
	}
	return { on: false, connected: false, peers: null, source: 'none' };
}

/** "2 other Link apps": a count only (Link never says who). */
export function linkAppsText(facts: LinkFacts): string {
	if (!facts.on) return 'Link is off';
	if (!facts.connected || facts.peers === null) return 'Link on, not connected yet';
	if (facts.peers === 0) return 'No other Link apps yet';
	return `${facts.peers} other Link app${facts.peers === 1 ? '' : 's'}`;
}

export function linkFactsTitle(facts: LinkFacts): string {
	const from =
		facts.source === 'page session'
			? "read by this page's Link session from the engine"
			: facts.source === 'engine watch'
				? "read from this laptop's engine (this page has not joined)"
				: 'not read yet';
	return `Ableton Link on this laptop, ${from}. Link counts every app in the session (Ableton, rekordbox, Traktor, another Open DJ) and never says who they are.`;
}

// ----- per-thing leave ------------------------------------------------------------

export interface LeaveControls {
	/** Link tab: shown while Link is on. */
	leaveLink: boolean;
	/** B2B tab: shown while in a B2B session with the partner. */
	endSession: boolean;
	/** B2B tab: "Forget <partner>", shown while paired. */
	forgetLabel: string | null;
	/** B2B tab: start the session with a paired partner when not in one. */
	startSession: boolean;
}

export function leaveControls(state: {
	linkOn: boolean;
	paired: boolean;
	partner: string | null;
}): LeaveControls {
	const inSession = state.linkOn && state.paired;
	return {
		leaveLink: state.linkOn,
		endSession: inSession,
		forgetLabel: state.paired ? `Forget ${state.partner || 'the other laptop'}` : null,
		startSession: state.paired && !state.linkOn
	};
}

// ----- nearby ---------------------------------------------------------------------

export interface NearbyPeerView {
	id: string;
	label: string;
	accepting: boolean;
	remembered: boolean;
	path: string | null;
}

export interface NearbyRow {
	id: string;
	text: string;
	action: 'reconnect' | 'ask' | null;
	actionLabel: string | null;
	title: string;
}

export function nearbyRow(peer: NearbyPeerView): NearbyRow {
	if (peer.remembered) {
		return {
			id: peer.id,
			text: `${peer.label} is nearby`,
			action: 'reconnect',
			actionLabel: 'Reconnect',
			title: `${peer.label} remembers this laptop: Reconnect needs no code and no prompt on their side.`
		};
	}
	if (peer.accepting) {
		return {
			id: peer.id,
			text: peer.label,
			action: 'ask',
			actionLabel: 'Ask to B2B',
			title: `Ask ${peer.label} to B2B: their screen shows Accept or Decline for 60 s.`
		};
	}
	return {
		id: peer.id,
		text: peer.label,
		action: null,
		actionLabel: null,
		title: `${peer.label} is not accepting B2B requests right now.`
	};
}

export interface OutgoingView {
	to_label: string;
	state: 'pending' | 'accepted' | 'declined' | 'expired' | 'cancelled' | 'failed';
	detail: string | null;
	expires_in_s: number;
}

export function outgoingText(o: OutgoingView): string {
	switch (o.state) {
		case 'pending':
			return `Asking ${o.to_label}... waiting for them to accept (${Math.ceil(o.expires_in_s)} s)`;
		case 'accepted':
			return `${o.to_label} accepted: you are paired.`;
		case 'declined':
			return `${o.to_label} declined.`;
		case 'expired':
			return `${o.to_label} did not answer in time.`;
		case 'cancelled':
			return 'Request cancelled.';
		case 'failed':
			return `Could not pair with ${o.to_label}${o.detail ? `: ${o.detail}` : ''}.`;
		default: {
			const unhandled: never = o.state;
			throw new Error(`Unhandled outgoing state: ${String(unhandled)}`);
		}
	}
}

export function requestPromptText(r: { from_label: string; replaces_peer_label: string | null }): {
	text: string;
	note: string | null;
} {
	return {
		text: `${r.from_label} wants to B2B with you`,
		note: r.replaces_peer_label
			? `Accepting replaces your pairing with ${r.replaces_peer_label}.`
			: null
	};
}

// ----- demo clash (B2BDEMO-06) ------------------------------------------------------

export interface ActiveThings {
	link_joined: boolean;
	link_peers: number;
	paired_with: string | null;
	session_with: string | null;
}

/** What "Leave and start demo" leaves, in the order it leaves them; empty = nothing to leave. */
export function demoConflictLines(active: ActiveThings): string[] {
	const lines: string[] = [];
	if (active.session_with) lines.push(`In a B2B session with ${active.session_with}`);
	if (active.link_joined)
		lines.push(
			`Link joined with ${active.link_peers} other app${active.link_peers === 1 ? '' : 's'}`
		);
	if (active.paired_with)
		lines.push(`Paired with ${active.paired_with} (stays paired; only disconnected for the demo)`);
	return lines;
}

/** The page-side view of what is active, before asking the engine. */
export function activeFromPage(state: {
	linkOn: boolean;
	linkPeers: number | null;
	pairedWith: string | null;
}): ActiveThings {
	return {
		link_joined: state.linkOn,
		link_peers: state.linkPeers ?? 0,
		paired_with: state.pairedWith,
		session_with: state.linkOn && state.pairedWith ? state.pairedWith : null
	};
}
