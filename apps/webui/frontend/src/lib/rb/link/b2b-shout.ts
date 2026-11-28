/**
 * LINK-29..31 B2B shout bubbles, pure half: the feed's types and every view
 * decision (is the button shown, which bubbles are open, labels and titles).
 * The live half (polling, send, reply) is `b2b-shout.svelte.ts`; the server is
 * `apps/webui/server/routes/b2b_shout.py`, and the preset list lives there
 * (`SHOUT_PRESETS`), delivered in every feed answer.
 */

export type ShoutReply = 'up' | 'wait' | 'down' | 'dismiss';

/** LINK-86: an EQ hint names a knob on the RECEIVER's laptop (a suggestion; never a remote change). */
export interface ShoutEqHint {
	deck: number;
	band: 'low' | 'mid' | 'high';
}

export interface ShoutPreset {
	id: string;
	text: string;
	attaches_track: boolean;
	eq_hint?: ShoutEqHint | null;
	/** LINK-104: false for a statement ("That was siiick"): no answer buttons, the bubble closes itself. */
	needs_reply: boolean;
}

export interface ShoutTrack {
	stable_id: string;
	title: string | null;
	artist: string | null;
	key: string | null;
	key_camelot: string | null;
	key_musical: string | null;
	bpm: number | null;
	source: string;
}

export interface Shout {
	id: string;
	seq: number;
	at_ms: number;
	from: string;
	preset_id: string;
	text: string;
	track: ShoutTrack | null;
	reply: ShoutReply | null;
	open: boolean;
	reply_at_ms?: number | null;
	eq_hint?: ShoutEqHint | null;
	/** LINK-104: decided by THIS engine from the preset id, so it is always present. */
	needs_reply: boolean;
}

export interface ShoutPeerStatus {
	url: string | null;
	reachable: boolean;
	code: string | null;
	message: string | null;
}

export interface ShoutFeed {
	machine: string;
	peer_machine: string | null;
	presets: ShoutPreset[];
	/** LINK-94, TEMPORARY: absent from an older engine. */
	free_text?: ShoutFreeText;
	incoming: Shout[];
	outgoing: Shout[];
	peer: ShoutPeerStatus;
}

/** Reply buttons on an incoming bubble, in order. Dismiss is the bubble's own close.
 * The wire value is the stable id (`up|wait|down`). Design audit item 15: text
 * labels, never icons (the design system has no icon set). */
export const SHOUT_REPLY_BUTTONS: ReadonlyArray<{
	reply: ShoutReply;
	label: string;
	title: string;
}> = [
	{ reply: 'up', label: 'YES', title: 'Yes, sounds good' },
	{ reply: 'wait', label: '1 SEC', title: 'Hold on a second' },
	{ reply: 'down', label: 'NO', title: 'No, not that' }
];

/** The short label of a reply, as the buttons print it (history, answer bubble). */
export const SHOUT_REPLY_LABEL: Readonly<Record<ShoutReply, string>> = {
	up: 'YES',
	wait: '1 SEC',
	down: 'NO',
	dismiss: 'SEEN'
};

export const SHOUT_REPLY_TEXT: Readonly<Record<ShoutReply, string>> = {
	up: 'yes',
	wait: '1 sec',
	down: 'no',
	dismiss: 'seen'
};

/** Most open incoming bubbles drawn at once (the rest wait their turn, newest first). */
export const MAX_OPEN_BUBBLES = 2;

/** The shout button shows only while Link is joined AND a peer URL is set. */
export function shoutButtonVisible(linkEnabled: boolean, feed: ShoutFeed | null): boolean {
	return linkEnabled && feed !== null && feed.peer.url !== null;
}

/** Open incoming shouts, newest first, capped at `MAX_OPEN_BUBBLES`. */
export function openIncoming(feed: ShoutFeed | null): Shout[] {
	if (feed === null) return [];
	return feed.incoming
		.filter((s) => s.open)
		.reverse()
		.slice(0, MAX_OPEN_BUBBLES);
}

/** How many open incoming shouts are waiting beyond the drawn ones. */
export function hiddenIncomingCount(feed: ShoutFeed | null): number {
	if (feed === null) return 0;
	return Math.max(0, feed.incoming.filter((s) => s.open).length - MAX_OPEN_BUBBLES);
}

/** The newest outgoing shout still open on this side (waiting, or answered and not closed). */
export function latestOpenOutgoing(feed: ShoutFeed | null): Shout | null {
	if (feed === null) return null;
	for (let i = feed.outgoing.length - 1; i >= 0; i -= 1) {
		if (feed.outgoing[i].open) return feed.outgoing[i];
	}
	return null;
}

/** One-line track summary: "Title - Artist | 8A | 124.0 BPM", missing fields omitted, never invented. */
export function trackLine(track: ShoutTrack): string {
	const parts = [[track.title ?? '(untitled)', track.artist].filter(Boolean).join(' - ')];
	if (track.key_camelot) parts.push(track.key_camelot);
	if (track.bpm !== null) parts.push(`${track.bpm.toFixed(1)} BPM`);
	return parts.join(' | ');
}

/** Hover title for the track line's numbers (house rule: numeric readouts explain themselves). */
export function trackTitle(track: ShoutTrack): string {
	const key = track.key_camelot
		? `key ${track.key_camelot} Camelot (${track.key_musical ?? track.key})`
		: 'key unknown';
	const bpm =
		track.bpm !== null
			? `${track.bpm.toFixed(1)} BPM is the track's analyzed tempo`
			: 'BPM unknown';
	return `${key}; ${bpm}; picked from ${track.source}`;
}

/** Wording used when the peer has no human-chosen name (LINK-34). */
export const PEER_FALLBACK_NAME = 'the other laptop';

/**
 * LINK-34: the peer's name as UI copy, never a raw hostname. The engine sends
 * `MDT_B2B_MACHINE_LABEL` when the operator set one, else `socket.gethostname()`
 * ("Peters-MacBook-Pro-2.local"). A dotted name, or the macOS default shape
 * ("Peters-MacBook-Pro-2", three or more hyphen-joined parts with a Mac
 * model word), reads as a hostname and becomes "the other laptop".
 */
export function peerDisplayName(raw: string | null): string {
	const name = raw?.trim() ?? '';
	if (name === '') return PEER_FALLBACK_NAME;
	if (name.includes('.')) return PEER_FALLBACK_NAME;
	if (
		/(^|-)(MacBook|iMac|Mac|Mini|Studio|Pro|Air)(-|$)/i.test(name) &&
		name.split('-').length >= 3
	) {
		return PEER_FALLBACK_NAME;
	}
	return name;
}

/**
 * LINK-34: an outgoing shout still waiting for its answer draws NO bubble (it
 * covered the "Mix out" controls beside LINK); the button carries a quiet
 * pending dot instead. Only an answered shout opens the sender's bubble.
 */
export function outgoingBubbleVisible(shout: Shout | null): boolean {
	return shout !== null && shout.reply !== null;
}

/** True while the newest open outgoing shout has no answer yet (the button's pending dot). */
export function outgoingPending(shout: Shout | null): boolean {
	return shout !== null && shout.reply === null;
}

/**
 * What the sender sees about its newest shout: hover text while pending, bubble text once
 * answered. LINK-105 (the maintainer, Mon 12 Oct 2026): the answer is quoted, `peter: "1 sec"`, so it
 * reads as the other DJ's words; a dismiss is not words, so it reads `seen by peter`.
 */
export function outgoingStatus(shout: Shout, peerName: string | null): string {
	const who = peerDisplayName(peerName);
	if (shout.reply === null) return `Sent "${shout.text}", waiting for ${who} to answer`;
	if (shout.reply === 'dismiss') return `seen by ${who}`;
	return `${who}: "${SHOUT_REPLY_TEXT[shout.reply]}"`;
}

/**
 * LINK-104 / LINK-105: does this bubble close itself after the countdown? An incoming
 * statement does (it asks nothing); an incoming question keeps its answer buttons and stays
 * until answered; an answered outgoing shout (the reply bubble) always does.
 */
export function bubbleAutoDismisses(shout: Shout, direction: 'in' | 'out'): boolean {
	if (direction === 'out') return shout.reply !== null;
	return !shout.needs_reply;
}

/** Why the button is inert/greyed, or null when the peer answered the last poll. */
export function peerProblem(feed: ShoutFeed | null): string | null {
	if (feed === null) return 'not polled yet';
	if (feed.peer.reachable) return null;
	return feed.peer.message ?? feed.peer.code ?? 'peer not reachable';
}

/** Last 10 both ways, newest first, for the menu's history list. */
export function shoutHistory(feed: ShoutFeed | null): Array<Shout & { direction: 'in' | 'out' }> {
	if (feed === null) return [];
	const all = [
		...feed.incoming.map((s) => ({ ...s, direction: 'in' as const })),
		...feed.outgoing.map((s) => ({ ...s, direction: 'out' as const }))
	];
	return all.sort((a, b) => b.at_ms - a.at_ms).slice(0, 10);
}

/** "12s ago" / "3m ago" for history rows. */
export function ageLabel(atMs: number, nowMs: number): string {
	const s = Math.max(0, Math.round((nowMs - atMs) / 1000));
	return s < 60 ? `${s}s ago` : `${Math.round(s / 60)}m ago`;
}

/** LINK-86: the receiver's own reading for an EQ hint bubble: "Your deck 2: LOW -0.0 dB · fader 80%". */
export function eqHintReading(
	hint: ShoutEqHint,
	channel: { eq_low: number; eq_mid: number; eq_high: number; fader: number } | null,
	dbFromKnob: (knob: number) => number
): { text: string; title: string } {
	const band = hint.band.toUpperCase();
	if (channel === null)
		return {
			text: `Your deck ${hint.deck}: ${band} --`,
			title: `Deck ${hint.deck} has no mixer channel on this laptop`
		};
	const knob =
		hint.band === 'low' ? channel.eq_low : hint.band === 'mid' ? channel.eq_mid : channel.eq_high;
	const db = dbFromKnob(knob);
	const level = knob <= 0.02 ? 'killed' : `${db >= 0 ? '+' : ''}${db.toFixed(1)} dB`;
	return {
		text: `Your deck ${hint.deck}: ${band} ${level} · fader ${Math.round(channel.fader * 100)}%`,
		title: `Your own deck ${hint.deck} ${band} knob and channel fader right now, so the hint is concrete. Only you turn it; nothing is changed remotely.`
	};
}

/** LINK-94 (TEMPORARY R&D capture): the free-text shout the menu offers, from the feed. */
export interface ShoutFreeText {
	id: string;
	max_chars: number;
	temporary: boolean;
}
