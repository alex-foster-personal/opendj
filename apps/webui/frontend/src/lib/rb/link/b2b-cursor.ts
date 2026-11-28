/**
 * B2BCURSOR-01..03 B2B peer cursor, pure half: the wire types, the shared layout
 * anchors, the deck remap, and every timing decision (send throttle, poll
 * cadence, fade). The live half (pointer capture, polling, the overlay) is
 * `components/rb/link/B2bPeerCursor.svelte`; the server is
 * `apps/webui/server/routes/b2b_cursor.py`.
 *
 * WHY ANCHORS, NOT PIXELS: the two laptops differ in size and layout, so a
 * cursor travels as (anchor region id, fraction across that region's box). The
 * sender's viewport fraction rides along as the fallback for a region the
 * reader's screen does not show.
 */

import { CURSOR_ANCHORS } from './link-constants.generated';

/** Anchor ids, in lookup order. LINKCONST-01: generated from apps/shared/link_constants.json, which the engine reads too. */
export { CURSOR_ANCHORS };
export type CursorAnchor = (typeof CURSOR_ANCHORS)[number];

/** How each anchor is found on THIS page. `viewport` has no element: it is the window. */
export const ANCHOR_SELECTORS: Readonly<Record<Exclude<CursorAnchor, 'viewport'>, string>> = {
	'deck-1': '.rb-deck[data-deck="1"]',
	'deck-2': '.rb-deck[data-deck="2"]',
	'deck-3': '.rb-deck[data-deck="3"]',
	'deck-4': '.rb-deck[data-deck="4"]',
	mixer: '.rb-mixer',
	browser: '[data-testid="browser-panel"]',
	topbar: '.rb-topbar'
};

/** One `closest()` query that finds whichever anchor region the pointer is in. */
export const ANCHOR_UNION_SELECTOR = Object.values(ANCHOR_SELECTORS).join(', ');

/**
 * The other DJ's decks as they appear on MY screen (B2B layout): their 1/2 are my 3/4,
 * and their 3/4 (their view of my decks) are my 1/2. Non-deck regions map to themselves.
 */
export const PEER_DECK_REMAP: Readonly<Record<string, CursorAnchor>> = {
	'deck-1': 'deck-3',
	'deck-2': 'deck-4',
	'deck-3': 'deck-1',
	'deck-4': 'deck-2'
};

/** Page sends its own cursor at most this often, and only when the pointer moved (about 15 Hz). */
export const SEND_INTERVAL_MS = 66;
/** Poll cadence while the peer cursor is live, while it is idle (faded), and while no peer answers. */
export const POLL_MS = 100;
export const POLL_IDLE_MS = 250;
export const POLL_NO_PEER_MS = 1000;
/** A cursor that has not moved for this long fades out. */
export const FADE_AFTER_MS = 5000;
/** The fade's own length (0 under prefers-reduced-motion). */
export const FADE_DURATION_MS = 400;

export interface CursorRect {
	left: number;
	top: number;
	width: number;
	height: number;
}

export interface CursorPosition {
	anchor: CursorAnchor;
	fx: number;
	fy: number;
	vx: number;
	vy: number;
}

export interface PeerCursor extends CursorPosition {
	visible: boolean;
	seq: number;
	age_ms: number;
}

export interface PeerCursorAnswer {
	peer: { url: string | null; reachable: boolean; code: string | null; message: string | null };
	machine: string | null;
	cursor: PeerCursor | null;
	rtt_ms: number | null;
	seq?: number;
	epoch?: string;
}

/** Where a peer cursor lands on this screen, and what its tag says. */
export interface ResolvedCursor {
	x: number;
	y: number;
	anchor: CursorAnchor;
	fellBack: boolean;
	tag: string;
}

function clamp01(value: number): number {
	return value < 0 ? 0 : value > 1 ? 1 : value;
}

/** Which anchor an element under the pointer belongs to; `viewport` when none. */
export function anchorOf(matches: (selector: string) => boolean): CursorAnchor {
	for (const anchor of CURSOR_ANCHORS) {
		if (anchor === 'viewport') return 'viewport';
		if (matches(ANCHOR_SELECTORS[anchor])) return anchor;
	}
	return 'viewport';
}

/** The wire position for a pointer at (clientX, clientY) inside `rect` (null = no anchor region). */
export function positionFromPointer(
	anchor: CursorAnchor,
	rect: CursorRect | null,
	clientX: number,
	clientY: number,
	viewportW: number,
	viewportH: number
): CursorPosition {
	const vx = clamp01(clientX / Math.max(1, viewportW));
	const vy = clamp01(clientY / Math.max(1, viewportH));
	if (anchor === 'viewport' || rect === null || rect.width <= 0 || rect.height <= 0) {
		return { anchor: 'viewport', fx: vx, fy: vy, vx, vy };
	}
	return {
		anchor,
		fx: clamp01((clientX - rect.left) / rect.width),
		fy: clamp01((clientY - rect.top) / rect.height),
		vx,
		vy
	};
}

/** Their anchor as it appears on my screen. */
export function remapPeerAnchor(anchor: CursorAnchor): CursorAnchor {
	return PEER_DECK_REMAP[anchor] ?? anchor;
}

function deckLabel(anchor: CursorAnchor): string | null {
	return anchor.startsWith('deck-') ? `their deck ${anchor.slice(5)}` : null;
}

/**
 * Land a peer cursor on this screen: the remapped anchor's box if this page shows
 * it, else the sender's viewport fraction (and the tag names their deck so the
 * fallback is never mistaken for a pointer at MY deck).
 */
export function resolvePeerCursor(
	cursor: CursorPosition,
	machine: string | null,
	rectOf: (anchor: CursorAnchor) => CursorRect | null,
	viewportW: number,
	viewportH: number
): ResolvedCursor {
	const name = machine ?? 'peer';
	const sub = deckLabel(cursor.anchor);
	const tag = sub === null ? name : `${name} - ${sub}`;
	const mapped = remapPeerAnchor(cursor.anchor);
	const rect = mapped === 'viewport' ? null : rectOf(mapped);
	if (rect !== null && rect.width > 0 && rect.height > 0) {
		return {
			x: rect.left + cursor.fx * rect.width,
			y: rect.top + cursor.fy * rect.height,
			anchor: mapped,
			fellBack: false,
			tag
		};
	}
	return {
		x: cursor.vx * viewportW,
		y: cursor.vy * viewportH,
		anchor: 'viewport',
		fellBack: mapped !== 'viewport',
		tag
	};
}

/** Whether the peer cursor is drawn (opaque): it exists, is in their window, moved recently, and is not over an open modal. */
export function peerCursorShown(cursor: PeerCursor | null, overModal: boolean): boolean {
	return cursor !== null && cursor.visible && cursor.age_ms < FADE_AFTER_MS && !overModal;
}

/** Whether (x, y) falls in any of `rects`. Index loop, no allocation: it runs once per animation frame. */
export function pointInAnyRect(x: number, y: number, rects: readonly CursorRect[]): boolean {
	for (let i = 0; i < rects.length; i += 1) {
		if (pointInRect(x, y, rects[i])) return true;
	}
	return false;
}

/** ms until a shown cursor must fade, counted locally from its age, so a slow poll cannot keep it up. */
export function msUntilFade(cursor: PeerCursor): number {
	return Math.max(0, FADE_AFTER_MS - cursor.age_ms);
}

/** Point-in-box (edges inclusive), for "would the cursor land on this modal". */
export function pointInRect(x: number, y: number, rect: CursorRect): boolean {
	return (
		x >= rect.left && x <= rect.left + rect.width && y >= rect.top && y <= rect.top + rect.height
	);
}

/**
 * What a `GET /cursor/peer` status means. A peer that is unset, down or refusing is a
 * 200 with `peer.reachable` false, and 403 is this engine's Link flag being off: both are
 * expected and draw nothing. Every other status is a failure of this engine or of the
 * wire contract, which the overlay reports rather than reading as "no peer".
 */
export function peerPollOutcome(status: number): 'answer' | 'flag-off' | 'failed' {
	if (status === 200) return 'answer';
	if (status === 403) return 'flag-off';
	return 'failed';
}

/**
 * What a `POST /cursor` status means for the next send. Only the 25 Hz cap (429) is
 * retried; every other failure, a 403 included (the overlay is mounted, so the flag being
 * off here is a mismatch worth seeing), is reported and NOT retried, so a broken engine
 * never turns one pointer move into a request stream.
 */
export function cursorSendOutcome(status: number): 'sent' | 'retry' | 'failed' {
	if (status === 200) return 'sent';
	if (status === 429) return 'retry';
	return 'failed';
}

/** Whether an answer names a peer to send to: until one does, a pointer move arms no send timer. */
export function peerNamed(answer: PeerCursorAnswer | null): boolean {
	return answer !== null && answer.peer.url !== null;
}

/** Next poll delay: fast while their cursor is live, slower while it is faded, slowest with no peer. */
export function nextPollDelay(answer: PeerCursorAnswer | null): number {
	if (answer === null || !answer.peer.reachable) return POLL_NO_PEER_MS;
	return peerCursorShown(answer.cursor, false) ? POLL_MS : POLL_IDLE_MS;
}

/** ms to wait before sending a moved pointer: 0 = send now. */
export function sendDelay(lastSentAtMs: number, nowMs: number): number {
	return Math.max(0, lastSentAtMs + SEND_INTERVAL_MS - nowMs);
}

/** Two positions are the same send (no movement worth a POST). */
export function samePosition(a: CursorPosition | null, b: CursorPosition): boolean {
	// vx/vy too: they are the receiver's fallback when the remapped anchor is absent.
	return (
		a !== null &&
		a.anchor === b.anchor &&
		a.fx === b.fx &&
		a.fy === b.fy &&
		a.vx === b.vx &&
		a.vy === b.vy
	);
}

/** Hover title for the name tag (house rule: numbers explain themselves). */
export function cursorTitle(answer: PeerCursorAnswer): string {
	const age =
		answer.cursor === null ? 'no cursor yet' : `moved ${answer.cursor.age_ms} ms ago (their clock)`;
	const rtt =
		answer.rtt_ms === null
			? 'round trip unknown'
			: `${answer.rtt_ms} ms engine-to-engine round trip`;
	return `${answer.machine ?? 'peer'}'s mouse: ${age}; ${rtt}`;
}
