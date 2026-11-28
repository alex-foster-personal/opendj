/**
 * LINK-60..42 B2B connection drop, pure half (ADR-0124). What happens when a
 * linked B2B session loses the other laptop, decided one tick at a time from
 * plain inputs, so every transition is unit-tested
 * (tests/unit/link-drop-policy.test.mjs). The live half is `link-drop.svelte.ts`.
 *
 * Two different failures, never folded into one:
 * - LINK DROP: Ableton Link no longer sees the other laptop (Carabiner reports
 *   0 peers after a peer was there), or Link stopped answering on this laptop
 *   (Carabiner gone). This one moves tempo, so it HOLDS.
 * - PEER CHANNEL DOWN: the HTTP peer channel (peer URL, SSH tunnel or token
 *   listener) does not answer. Tempo and beat still travel over Link; only the
 *   PEER row and the shouts wait. Named in the PEER row, nothing is held.
 *
 * The hold (the maintainer's approved design, mock v5 card V5-3):
 * - normal -> held: a linked session (Link joined, Carabiner answering, at
 *   least one peer seen) loses its peers or its Carabiner. Both laptops keep
 *   the session tempo: this laptop's master deck tempo is locked and YOUR TURN
 *   and tempo ramps wait.
 * - held -> solo: Play solo leaves Link. The tempo stays where it is and is
 *   this laptop's own again.
 * - held -> restored -> normal: the connection came back with nobody pressing
 *   Play solo. Link's own phase lock re-locks the follower by tempo trims
 *   (never a seek), so nothing snaps; the banner says so for a few seconds.
 * - solo -> normal: Rejoin joins Link again and FOLLOWS the session.
 * A session that never saw a peer (practice alone) and a deliberate LEAVE
 * never hold.
 */

export type LinkDropKind = 'link_peers' | 'link_engine' | 'link_clock_slow' | 'link_clock_silent';
/** LINKCLOCK-01: the Link clock's own trouble, as the session reports it in its `clockIssue` field. */
export type { LinkClockIssue } from './link-session-state.svelte';
import type { LinkClockIssue } from './link-session-state.svelte';
export type LinkDropPhase = 'normal' | 'held' | 'solo' | 'restored';

/** One tick's reading of the stores. */
export interface LinkDropInput {
	nowMs: number;
	/** The B2B Link session is on (linkSession.enabled). */
	linkEnabled: boolean;
	/** Carabiner answers (linkSession.connected). */
	connected: boolean;
	peers: number;
	sessionBpm: number | null;
	/** The HTTP peer channel: true answered, false failed, null not set up / unknown. */
	peerChannelUp: boolean | null;
	/** The page's Link clock poll is slow or silent (link-session `clockIssue`). */
	clockIssue: LinkClockIssue;
}

export interface LinkDropState {
	phase: LinkDropPhase;
	/** A peer was seen in this session, so losing it is a drop (never a practice session). */
	armed: boolean;
	/** The session tempo at the last linked tick: what the hold keeps. */
	linkedBpm: number | null;
	drop: { kind: LinkDropKind; atMs: number; bpm: number | null } | null;
	soloAtMs: number | null;
	restoredAtMs: number | null;
	/** When the HTTP peer channel stopped answering after it had answered, or null. */
	peerChannelDownSinceMs: number | null;
	peerChannelWasUp: boolean;
	/** The last Play solo / Rejoin failure, shown on the banner, or null. */
	actionError: string | null;
}

/** What the live half must do after a pure transition, in order. */
export type LinkDropEffect =
	{ type: 'link_session'; enabled: boolean } | { type: 'link_role'; role: 'following' };

/** How often the live half reads the stores (the banner's "checked every" figure). */
export const LINK_DROP_TICK_MS = 1000;
/** How long the "connection back" line stays before the banner goes away. */
export const LINK_DROP_RESTORED_SHOW_MS = 6000;

export const LINK_DROP_INITIAL: LinkDropState = Object.freeze({
	phase: 'normal',
	armed: false,
	linkedBpm: null,
	drop: null,
	soloAtMs: null,
	restoredAtMs: null,
	peerChannelDownSinceMs: null,
	peerChannelWasUp: false,
	actionError: null
}) as LinkDropState;

function isLinked(input: LinkDropInput): boolean {
	return input.linkEnabled && input.connected && input.peers > 0 && input.clockIssue === null;
}

function dropKind(input: LinkDropInput): LinkDropKind {
	if (!input.connected) return 'link_engine';
	if (input.clockIssue === 'silent') return 'link_clock_silent';
	if (input.clockIssue === 'slow') return 'link_clock_slow';
	return 'link_peers';
}

function trackPeerChannel(
	state: LinkDropState,
	input: LinkDropInput
): Pick<LinkDropState, 'peerChannelDownSinceMs' | 'peerChannelWasUp'> {
	if (input.peerChannelUp === true) return { peerChannelDownSinceMs: null, peerChannelWasUp: true };
	if (input.peerChannelUp === false && state.peerChannelWasUp) {
		return {
			peerChannelDownSinceMs: state.peerChannelDownSinceMs ?? input.nowMs,
			peerChannelWasUp: true
		};
	}
	return {
		peerChannelDownSinceMs: state.peerChannelDownSinceMs,
		peerChannelWasUp: state.peerChannelWasUp
	};
}

/** One tick: the next state from the current one and the stores. Pure. */
export function stepLinkDrop(state: LinkDropState, input: LinkDropInput): LinkDropState {
	const channel = trackPeerChannel(state, input);
	const linked = isLinked(input);
	const linkedBpm = linked && input.sessionBpm !== null ? input.sessionBpm : state.linkedBpm;
	if (state.phase === 'normal' || state.phase === 'restored') {
		if (!input.linkEnabled) {
			// LEAVE (or never joined): a deliberate exit is never a drop.
			return {
				...state,
				...channel,
				phase: 'normal',
				armed: false,
				linkedBpm: null,
				drop: null,
				restoredAtMs: null
			};
		}
		if (linked) {
			const restoredOver =
				state.phase === 'restored' &&
				state.restoredAtMs !== null &&
				input.nowMs - state.restoredAtMs >= LINK_DROP_RESTORED_SHOW_MS;
			return {
				...state,
				...channel,
				phase: restoredOver ? 'normal' : state.phase,
				armed: true,
				linkedBpm,
				restoredAtMs: restoredOver ? null : state.restoredAtMs
			};
		}
		if (state.armed) {
			const kind: LinkDropKind = dropKind(input);
			return {
				...state,
				...channel,
				phase: 'held',
				drop: { kind, atMs: input.nowMs, bpm: state.linkedBpm },
				restoredAtMs: null,
				actionError: null
			};
		}
		return { ...state, ...channel };
	} else if (state.phase === 'held') {
		if (!input.linkEnabled) {
			// LEAVE or the LINK button while held is the same choice as Play solo.
			return { ...state, ...channel, phase: 'solo', soloAtMs: input.nowMs };
		}
		if (linked) {
			return {
				...state,
				...channel,
				phase: 'restored',
				drop: null,
				restoredAtMs: input.nowMs,
				linkedBpm,
				actionError: null
			};
		}
		if (state.drop === null) throw new Error('link drop: held without a drop record');
		const kind: LinkDropKind = dropKind(input);
		return { ...state, ...channel, drop: { ...state.drop, kind } };
	} else if (state.phase === 'solo') {
		if (input.linkEnabled) {
			// Joined again some other way (JOIN in the panel, an agent): that is a rejoin.
			return {
				...state,
				...channel,
				phase: 'normal',
				armed: true,
				drop: null,
				soloAtMs: null,
				actionError: null
			};
		}
		return { ...state, ...channel };
	}
	const exhaustive: never = state.phase;
	throw new Error(`link drop: unhandled phase ${String(exhaustive)}`);
}

/** Play solo: only while held. Leaves Link; the deck tempo is untouched, so nothing jumps. */
export function playSoloTransition(
	state: LinkDropState,
	nowMs: number
): { state: LinkDropState; effects: LinkDropEffect[] } {
	if (state.phase !== 'held')
		throw new Error(`Play solo is offered only while the tempo is held (now ${state.phase})`);
	return {
		state: { ...state, phase: 'solo', soloAtMs: nowMs, actionError: null },
		effects: [{ type: 'link_session', enabled: false }]
	};
}

/** Rejoin: only while solo. Joins Link and FOLLOWS, so the decks glide back onto the shared beat. */
export function rejoinTransition(state: LinkDropState): {
	state: LinkDropState;
	effects: LinkDropEffect[];
} {
	if (state.phase !== 'solo')
		throw new Error(`Rejoin is offered only while playing solo (now ${state.phase})`);
	return {
		state: {
			...state,
			phase: 'normal',
			armed: true,
			drop: null,
			soloAtMs: null,
			actionError: null
		},
		effects: [
			{ type: 'link_session', enabled: true },
			{ type: 'link_role', role: 'following' }
		]
	};
}

// ------------------------------------------------------------------ gates

function heldBpmText(state: LinkDropState): string {
	return state.drop?.bpm == null ? '--' : state.drop.bpm.toFixed(2);
}

/** Why `deck`'s tempo control is locked by the hold, or null. Only the deck the session drives. */
export function dropTempoLockReason(
	state: LinkDropState,
	deck: number,
	sessionDeck: number | null
): string | null {
	if (state.phase !== 'held' || sessionDeck === null || deck !== sessionDeck) return null;
	return `Tempo held at ${heldBpmText(state)} BPM while the connection is down, so both laptops stay together. Play solo to set it on this laptop alone.`;
}

/** Why taking the turn (YOUR TURN, `link_role` on_air) and tempo ramps wait right now, or null. */
export function dropTakeOverBlockedReason(state: LinkDropState): string | null {
	if (state.phase !== 'held') return null;
	return `YOUR TURN and tempo ramps wait while the connection is down (tempo held at ${heldBpmText(state)} BPM). Play solo to set this laptop's tempo alone.`;
}

// ------------------------------------------------------------------- copy

/** HH:MM in local time, for "lost at 21:43". */
export function clockLabel(ms: number): string {
	const d = new Date(ms);
	return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

function sentenceCase(text: string): string {
	return text.length === 0 ? text : text[0].toUpperCase() + text.slice(1);
}

export type LinkDropTone = 'held' | 'solo' | 'back' | 'restored';

/** LINK-99: per drop kind, the failure of THIS laptop's own Link, or null when the peers dropped. */
const LOCAL_LINK_FAULT: Readonly<Record<LinkDropKind, string | null>> = {
	link_peers: null,
	link_engine: 'Link stopped answering on this laptop',
	link_clock_slow: 'The Link clock on this laptop went slow',
	link_clock_silent: 'The Link clock on this laptop stopped'
};

export interface LinkDropBanner {
	tone: LinkDropTone;
	/** One line: the failure, named plainly. */
	message: string;
	/** What to do next / what the app is doing. */
	detail: string;
	/** The cause, in full, for the hover title. */
	title: string;
	action: 'solo' | 'rejoin' | null;
}

/**
 * The drop banner for `state`, or null when there is none. `peerName` is
 * already display-safe ("Peter" or "the other laptop"); `cause` is the raw
 * reason (Carabiner error, ConnectError text), shown only in the title.
 */
export function linkDropBanner(
	state: LinkDropState,
	peerName: string,
	cause: string | null
): LinkDropBanner | null {
	const every = `${LINK_DROP_TICK_MS / 1000} s`;
	// The raw failure (it can name an address) goes in the title; the line only says it failed.
	const error =
		state.actionError === null ? '' : ' The last try did not go through (reason in the hover).';
	const errorTitle = state.actionError === null ? '' : ` Last try failed: ${state.actionError}`;
	if (state.phase === 'held') {
		if (state.drop === null) throw new Error('link drop: held without a drop record');
		const at = clockLabel(state.drop.atMs);
		const bpm = heldBpmText(state);
		const held = `Tempo held at ${bpm} BPM until it is back.`;
		const kind = state.drop.kind;
		const lines: Record<LinkDropKind, { message: string; title: string }> = {
			link_peers: {
				message: `Connection to ${peerName} lost at ${at}. ${held}`,
				title: 'Ableton Link sees no other laptop in the session any more.'
			},
			link_engine: {
				message: `Link stopped answering on this laptop at ${at}. ${held}`,
				title: 'Carabiner, the Link bridge on this laptop, is not answering.'
			},
			link_clock_slow: {
				message: `The Link clock on this laptop went slow at ${at}. ${held}`,
				title: 'The Link clock answers late, so the lock holds on the last session timeline.'
			},
			link_clock_silent: {
				message: `The Link clock on this laptop stopped at ${at}. ${held}`,
				title:
					"The Link clock has not answered, so the lock holds on the last session timeline; a peer's tempo change is not seen until it answers."
			}
		};
		return {
			tone: 'held',
			message: lines[kind].message,
			detail: `Checking again every ${every}. Play solo to set this laptop's tempo alone.${error}`,
			title: `${lines[kind].title}${cause ? ` ${cause}` : ''}${errorTitle}`,
			action: 'solo'
		};
	} else if (state.phase === 'solo') {
		const local = state.drop === null ? null : LOCAL_LINK_FAULT[state.drop.kind];
		if (local !== null && state.drop !== null) {
			// LINK-99: THIS laptop's Link failed, so the other laptop answering says nothing about it.
			return {
				tone: 'solo',
				message: `Playing solo. ${local} at ${clockLabel(state.drop.atMs)}, so the tempo here is its own.`,
				detail: `Rejoin when Link on this laptop answers again; the decks glide onto the shared beat, nothing snaps.${error}`,
				title: `Left the Link session at ${state.soloAtMs === null ? '--' : clockLabel(state.soloAtMs)} with Play solo.${cause ? ` ${cause}` : ''}${errorTitle}`,
				action: 'rejoin'
			};
		}
		const back = state.peerChannelWasUp && state.peerChannelDownSinceMs === null;
		return {
			tone: back ? 'back' : 'solo',
			message: back
				? `${sentenceCase(peerName)} answers again. Playing solo until Rejoin.`
				: 'Playing solo. The tempo on this laptop is its own.',
			detail: back
				? `Rejoin follows the shared tempo; the decks glide onto the beat, nothing snaps.${error}`
				: `${sentenceCase(peerName)} is still unreachable. Rejoin to follow the shared tempo again.${error}`,
			title: `Left the Link session at ${state.soloAtMs === null ? '--' : clockLabel(state.soloAtMs)} with Play solo.${cause ? ` ${cause}` : ''}${errorTitle}`,
			action: 'rejoin'
		};
	} else if (state.phase === 'restored') {
		return {
			tone: 'restored',
			message: `Connection to ${peerName} back at ${state.restoredAtMs === null ? '--' : clockLabel(state.restoredAtMs)}.`,
			detail: 'Re-locking by small tempo nudges; nothing snaps.',
			title:
				'Ableton Link sees the other laptop again. The hold ended by itself because nobody pressed Play solo.',
			action: null
		};
	} else if (state.phase === 'normal') {
		return null;
	}
	const exhaustive: never = state.phase;
	throw new Error(`link drop: unhandled phase ${String(exhaustive)}`);
}

/** Plain data for the agent mirror (ui-mirror `link_session.drop`). */
export function linkDropMirror(
	state: LinkDropState,
	peerName: string,
	cause: string | null
): Record<string, unknown> {
	const banner = linkDropBanner(state, peerName, cause);
	return {
		phase: state.phase,
		kind: state.drop?.kind ?? null,
		held_bpm: state.drop?.bpm ?? null,
		dropped_at_ms: state.drop?.atMs ?? null,
		peer_channel_down_since_ms: state.peerChannelDownSinceMs,
		banner:
			banner === null
				? null
				: { message: banner.message, detail: banner.detail, action: banner.action },
		take_over_blocked_reason: dropTakeOverBlockedReason(state),
		action_error: state.actionError
	};
}
