/**
 * LINK-20..23: the B2B Link UI's dispatcher half. `link_arm` and the
 * `link_session` mirror entry land here, so the panel, the play button and an
 * agent all go through the same code and read the same values.
 *
 * Loaded on demand by `link-session-lazy.ts` (with the store, its math and the
 * B2B components it re-exports), never at page boot; import that module, not
 * this one.
 */
import { linkBeatNow } from './link-beat-now';
import {
	armQuantizedPlay,
	cancelQuantizedPlay,
	playArmedNow,
	linkQuantizedPlayDefault,
	linkDeckBarPhases,
	linkAudioClockReason,
	linkHoldTickHealth,
	linkLaneGrid,
	linkSession,
	linkPhraseClaim,
	linkTakeOverClaim,
	linkTempoLockReason
} from './link-session.svelte';
import { linkSessionMirror } from './link-view';
import { readPeerMirror } from './b2b-peer-registry';
import { linkDropView } from './link-drop.svelte';

export {
	installLinkSession,
	linkBarStartReady,
	linkHeldOffsetMs,
	linkHeardBeatAtPerfMs,
	linkHoldsDeck,
	linkQuantizedPlayDefault,
	linkLaneGrid,
	linkSessionOwnsTempo,
	linkTempoLockReason,
	linkTimelineBeatAtPerfMs,
	noteEngineLink,
	nudgeLinkOffset,
	resumeLinkSession,
	setLinkRole,
	startLinkSession,
	startOnLinkBar,
	stopLinkSession
} from './link-session.svelte';
export { default as DeckLinkBadge } from '$lib/components/rb/link/DeckLinkBadge.svelte';
export { default as LinkTopBarStatus } from '$lib/components/rb/link/LinkTopBarStatus.svelte';

/** Arm or cancel a quantized play on the next Link bar for `deck`; `playNow` with `armed: false`
 * drops an armed start and plays now instead (LINK-115, the armed deck's Shift+click). */
export function armLinkPlay(deck: 1 | 2 | 3 | 4, armed: boolean, playNow = false): void {
	if (armed && playNow)
		throw new Error('link_arm: play_now goes with armed false (it disarms and plays now)');
	if (armed) armQuantizedPlay(deck);
	else if (playNow) playArmedNow(deck);
	else cancelQuantizedPlay(deck);
}

/** What the B2B Link UI shows right now, as plain data for ui-mirror. */
export function linkSessionView(): Record<string, unknown> {
	const locked = linkSession.lockedDeck;
	const now = performance.now();
	const grid = linkLaneGrid(now);
	return {
		...linkSessionMirror(linkSession, linkBeatNow(now), {
			quantizedPlayDefault: linkQuantizedPlayDefault(),
			tempoLockedReason: locked === null ? null : linkTempoLockReason(locked),
			nowMs: now
		}),
		// LINK-26: what the PEER row shows (the other laptop's decks), or why not.
		peer: readPeerMirror(),
		// LINK-60..42: the connection-drop hold (phase, banner, Take over gate).
		drop: linkDropView(),
		// LINK-92 (M-72): this laptop's take-over claim; the peer reads it as now-playing `link`.
		take_over: linkTakeOverClaim(),
		// LINK-113: this laptop's OWN grid (MASTER deck or Link count); the peer reads it as now-playing `link_phrase`.
		phrase: linkPhraseClaim(now),
		// LINK-108: the grid the lane and phrase lines draw, and whose (agents read the lane's source here).
		lane_grid: { anchor_beat: grid.anchorBeat, source: grid.source, from: grid.from },
		// LINK-114: every playing deck's bar phase vs the Link and lane bars, at ONE instant.
		deck_bar_phase: linkDeckBarPhases(),
		// LINK-114: whether the hold tick is alive (a frozen locked_deck shows here).
		hold: linkHoldTickHealth(),
		// LINKCTX-01: why the audio-clock readings above are null (no audio graph yet), else null.
		audio_clock: linkAudioClockReason()
	};
}
