/**
 * LINK-60..42 B2B connection drop, live half (ADR-0124). Reads the Link session
 * store and the PEER channel once per `LINK_DROP_TICK_MS`, runs the pure policy
 * (`link-drop-policy.ts`), and carries out Play solo and Rejoin through the
 * typed dispatcher (`link_session`, `link_role`), the same commands the B2B
 * panel, HTTP and the CLI send.
 *
 * It never writes tempo itself. The hold works by what it gates:
 * - the session deck's tempo control (`linkDropTempoLockReason`, Deck.svelte),
 * - taking the turn (YOUR TURN, `link_role` on_air) and tempo ramps (`linkDropTakeOverBlockedReason`,
 *   enforced on the `link_role` command in performance-features.ts),
 * while link-session.svelte.ts keeps following its own (unchanged) session
 * timeline, so the follower re-locks by tempo trims when Link returns.
 *
 * Agent parity: `window.__mdtLinkDrop` = { state(), playSolo(), rejoin() }, and
 * the ui-mirror reads `link_session.drop`.
 */
import { linkSession } from './link-session-state.svelte';
import { noteLinkDrop } from './link-continuity.svelte';
import { readPeerMirror } from './b2b-peer-registry';
import { peerDisplayName } from './b2b-shout';
import {
	LINK_DROP_INITIAL,
	LINK_DROP_TICK_MS,
	dropTakeOverBlockedReason,
	dropTempoLockReason,
	linkDropBanner,
	linkDropMirror,
	playSoloTransition,
	rejoinTransition,
	stepLinkDrop,
	type LinkDropBanner,
	type LinkDropEffect,
	type LinkDropInput,
	type LinkDropState
} from './link-drop-policy';
import { runPerformanceCommandFromUi } from '../performance-ipc.svelte';

export const linkDrop = $state<{ state: LinkDropState }>({ state: { ...LINK_DROP_INITIAL } });

/** Peer reasons that mean the HTTP peer channel failed (as opposed to "not set up"). */
const CHANNEL_DOWN_REASONS: ReadonlySet<string> = new Set([
	'unreachable',
	'peer_refused',
	'peer_error',
	'no_page',
	'stale'
]);
const CHANNEL_UNKNOWN_REASONS: ReadonlySet<string> = new Set([
	'not_started',
	'no_peer_url',
	'flag_off'
]);

//---------------------------------------------------------------- readings

function _peerChannelUp(peer: Record<string, unknown>): boolean | null {
	const reason = peer.reason;
	if (reason === null) return true;
	if (typeof reason !== 'string')
		throw new Error(`link drop: peer mirror reason is ${typeof reason}`);
	if (CHANNEL_DOWN_REASONS.has(reason)) return false;
	if (CHANNEL_UNKNOWN_REASONS.has(reason)) return null;
	throw new Error(`link drop: unknown peer reason ${reason}`);
}

function _reading(nowMs: number): LinkDropInput {
	return {
		nowMs,
		linkEnabled: linkSession.enabled,
		connected: linkSession.connected,
		peers: linkSession.peers,
		sessionBpm: linkSession.bpm,
		peerChannelUp: _peerChannelUp(readPeerMirror()),
		clockIssue: linkSession.clockIssue
	};
}

/** The peer as UI copy: the operator's label, else "the other laptop". Never a hostname. */
export function linkDropPeerName(): string {
	const machine = readPeerMirror().machine;
	return peerDisplayName(typeof machine === 'string' ? machine : null);
}

/** The raw cause, for hover titles only: Carabiner's error, or the peer channel's failure and URL. */
export function linkDropCause(): string | null {
	const state = linkDrop.state;
	// Carabiner or the Link clock: link-session's own error string, raw, for the title.
	if (state.drop !== null && state.drop.kind !== 'link_peers') return linkSession.lastError;
	const peer = readPeerMirror();
	if (_peerChannelUp(peer) !== false) return null;
	const where = typeof peer.peer_url === 'string' ? ` at ${peer.peer_url}` : '';
	const detail = typeof peer.message === 'string' ? ` (${peer.message})` : '';
	return `The peer channel${where} is down too: ${String(peer.reason_text)}${detail}`;
}

//------------------------------------------------------------------- tick

/** Every state write goes through here, so each drop-policy phase change is recorded (B2BSLO-04). */
function _setState(next: LinkDropState): void {
	const before = linkDrop.state;
	linkDrop.state = next;
	if (next.phase === before.phase) return;
	const drop = next.drop ?? before.drop;
	noteLinkDrop({
		from: before.phase,
		to: next.phase,
		dropKind: drop?.kind ?? null,
		bpm: next.drop?.bpm ?? linkSession.bpm
	});
}

export function tickLinkDrop(nowMs: number = Date.now()): void {
	_setState(stepLinkDrop(linkDrop.state, _reading(nowMs)));
}

let _timer: ReturnType<typeof setInterval> | null = null;

/** Start the watch and the agent hook (WaveformStack, always mounted on /performance). */
export function startLinkDropWatch(): () => void {
	if (_timer === null) {
		tickLinkDrop();
		_timer = setInterval(() => tickLinkDrop(), LINK_DROP_TICK_MS);
	}
	const hook = { state: linkDropView, playSolo: linkDropPlaySolo, rejoin: linkDropRejoin };
	(window as unknown as { __mdtLinkDrop?: typeof hook }).__mdtLinkDrop = hook;
	return () => {
		if (_timer !== null) clearInterval(_timer);
		_timer = null;
		delete (window as unknown as { __mdtLinkDrop?: typeof hook }).__mdtLinkDrop;
	};
}

//---------------------------------------------------------------- actions

async function _run(effects: LinkDropEffect[]): Promise<void> {
	for (const effect of effects) {
		const result = await runPerformanceCommandFromUi(effect);
		if (!result.ok) {
			const error =
				result.reason === 'failed'
					? result.error
					: new Error(`${effect.type} not run: no command session`);
			throw error instanceof Error ? error : new Error(String(error));
		}
	}
}

function _message(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

/** Play solo: leave Link, keep the tempo. Throws (and says so on the banner) when it cannot. */
export async function linkDropPlaySolo(): Promise<Record<string, unknown>> {
	const before = linkDrop.state;
	const { state, effects } = playSoloTransition(before, Date.now());
	_setState(state);
	try {
		await _run(effects);
	} catch (error) {
		_setState({ ...before, actionError: _message(error) });
		throw error;
	}
	return linkDropView();
}

/** Rejoin: join Link and FOLLOW, so the decks glide back onto the shared beat. */
export async function linkDropRejoin(): Promise<Record<string, unknown>> {
	const before = linkDrop.state;
	const { state, effects } = rejoinTransition(before);
	_setState(state);
	try {
		await _run(effects);
	} catch (error) {
		_setState({ ...before, actionError: _message(error) });
		throw error;
	}
	return linkDropView();
}

//------------------------------------------------------------------ views

export function linkDropBannerNow(): LinkDropBanner | null {
	return linkDropBanner(linkDrop.state, linkDropPeerName(), linkDropCause());
}

/** The hold's lock on `deck`'s tempo (the deck the session drives), or null. */
export function linkDropTempoLockReason(deck: number): string | null {
	return dropTempoLockReason(linkDrop.state, deck, linkSession.lockedDeck);
}

export function linkDropTakeOverBlockedReason(): string | null {
	return dropTakeOverBlockedReason(linkDrop.state);
}

/** The lanes stay on screen while a banner is up, even after Play solo left Link. */
export function linkDropBannerVisible(): boolean {
	return linkDrop.state.phase !== 'normal';
}

/** `link_session.drop` for the ui-mirror and `__mdtLinkDrop.state()`. */
export function linkDropView(): Record<string, unknown> {
	return linkDropMirror(linkDrop.state, linkDropPeerName(), linkDropCause());
}
