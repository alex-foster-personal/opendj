/**
 * B2B Link session, the eager facade the performance page imports. The store
 * (`link-session.svelte.ts`), its math and the deck badge, sync lane and top-bar
 * status load in one dynamic import (`loadLinkLive`) on the first JOIN, role
 * change, quantized play or engine re-attach, so a page that never uses Link
 * never downloads them. Until then no session has run, so every gate here
 * answers what the store answers in that state: not live, nothing held,
 * nothing locked, nothing armed. `linkSession` itself lives in the eager leaf
 * (`link-session-state.svelte.ts`).
 */
import { linkChunk, linkSession, type LinkRole } from './link-session-state.svelte';
import {
	linkPlayAction as playActionFor,
	linkPlayTitle as playTitleFor,
	linkSessionMirror,
	type LinkPlayAction
} from './link-view';
import { readPeerMirror } from './b2b-peer-registry';
import { linkDropView } from './link-drop.svelte';

type LinkLive = typeof import('./link-session-ui');
type Wiring = Parameters<LinkLive['installLinkSession']>;
type EngineLinkStatus = Parameters<LinkLive['noteEngineLink']>[0];
type QuantizedStart = Awaited<ReturnType<LinkLive['startOnLinkBar']>>;
type LinkStartDispatch = Parameters<LinkLive['startOnLinkBar']>[1];

let _live: LinkLive | null = null;
let _loading: Promise<LinkLive> | null = null;
let _wiring: Wiring = [null, null];

/** Load the Link chunk (store, math, B2B components) once. */
export function loadLinkLive(): Promise<LinkLive> {
	_loading ??= import('./link-session-ui').then((live) => {
		live.installLinkSession(..._wiring);
		_live = live;
		linkChunk.loaded = true;
		return live;
	});
	return _loading;
}

export function installLinkSession(...wiring: Wiring): void {
	_wiring = wiring;
	_live?.installLinkSession(...wiring);
}

export async function startLinkSession(): Promise<void> {
	await (await loadLinkLive()).startLinkSession();
}

/** LINK-100: re-attach to a session the engine still holds (page reload, an agent's join). */
export async function resumeLinkSession(): Promise<boolean> {
	return (await loadLinkLive()).resumeLinkSession();
}

export async function setLinkRole(role: LinkRole): Promise<void> {
	await (await loadLinkLive()).setLinkRole(role);
}

/** Start `deck` on the next Link bar, its tempo and play through `dispatch` (P2-11); the store
 * refuses it with the reason when no session runs. */
export async function startOnLinkBar(
	deck: number,
	dispatch: LinkStartDispatch
): Promise<QuantizedStart> {
	return (await loadLinkLive()).startOnLinkBar(deck, dispatch);
}

export function stopLinkSession(): void {
	_live?.stopLinkSession();
}

/** LINK-54: the engine's LINK state while no B2B session runs (the store's own rule before it loads). */
export function noteEngineLink(status: EngineLinkStatus): void {
	if (_live !== null) _live.noteEngineLink(status);
	else
		linkSession.engineLink = {
			enabled: status.enabled,
			connected: status.connected,
			peers: status.peers
		};
}

export function linkSessionOwnsTempo(): boolean {
	return _live?.linkSessionOwnsTempo() ?? false;
}

export function linkQuantizedPlayDefault(): boolean {
	return _live?.linkQuantizedPlayDefault() ?? false;
}

export function linkTempoLockReason(deck: number): string | null {
	return _live?.linkTempoLockReason(deck) ?? null;
}

export function linkBarStartReady(): boolean {
	return _live?.linkBarStartReady() ?? false;
}

export function linkHoldsDeck(deck: number): boolean {
	return _live?.linkHoldsDeck(deck) ?? false;
}

/** The DJ's held phase offset for `deck` (ms); none before a session has held a deck. */
export function linkHeldOffsetMs(deck: number): number {
	return _live?.linkHeldOffsetMs(deck) ?? 0;
}

/** Move the held offset; false (nothing held) before the store loads, as after it. */
export function nudgeLinkOffset(deck: number, deltaMs: number): boolean {
	if (!Number.isFinite(deltaMs))
		throw new RangeError(`link nudge: offset must be finite, got ${deltaMs}`);
	return _live?.nudgeLinkOffset(deck, deltaMs) ?? false;
}

export function linkTimelineBeatAtPerfMs(perfMs: number): number | null {
	return _live?.linkTimelineBeatAtPerfMs(perfMs) ?? null;
}

/** P2-10: the session beat the room hears; null before a session has run, as after. */
export function linkHeardBeatAtPerfMs(perfMs: number, masterDelayMs: number): number | null {
	return _live?.linkHeardBeatAtPerfMs(perfMs, masterDelayMs) ?? null;
}

/** LINK-108: the MASTER-grid anchor every waveform row's phrase lines run through, the same one
 * the LINK lane numbers its bars from. Only asked once a heard beat exists, which needs the
 * store; with no store loaded there is no session, so the raw count's 0. */
export function linkLaneAnchorBeat(nowMs: number): number {
	return _live?.linkLaneGrid(nowMs).anchorBeat ?? 0;
}

/** What a play click does (link-view `linkPlayAction`); with no session loaded, the engine's own play. */
export function linkPlayAction(
	deck: number,
	deckPlaying: boolean,
	modifier: boolean
): LinkPlayAction {
	return playActionFor(linkSession, deck, deckPlaying, modifier, linkQuantizedPlayDefault());
}

/** The play button's Link title (link-view `linkPlayTitle`), or null for the deck's own. */
export function linkPlayTitle(deck: number, deckPlaying: boolean): string | null {
	return playTitleFor(linkSession, deck, deckPlaying, linkQuantizedPlayDefault());
}

/** The B2B components, or null until the Link chunk loads. Reads `linkChunk`, so a
 * caller's `$derived` re-runs once the chunk lands. */
export function linkComponents(): LinkLive | null {
	return linkChunk.loaded ? _live : null;
}

export function armLinkPlay(deck: 1 | 2 | 3 | 4, armed: boolean, playNow = false): void {
	if (_live !== null) _live.armLinkPlay(deck, armed, playNow);
	else if (armed || playNow)
		throw new Error('Quantized play needs a live Link session (not joined)');
}

/** The `link_session` mirror entry. Before the store loads: the same projection of the
 * leaf's initial view, no beat, and the take-over claim of a laptop that never took over. */
export function linkSessionView(): Record<string, unknown> {
	if (_live !== null) return _live.linkSessionView();
	return {
		...linkSessionMirror(linkSession, null, {
			quantizedPlayDefault: false,
			tempoLockedReason: null
		}),
		peer: readPeerMirror(),
		drop: linkDropView(),
		take_over: { role: linkSession.role, took_seq: null, peer_id: null },
		// P2-10: no session has run, so there is no phrase to publish and no lane grid.
		phrase: null,
		lane_grid: null,
		deck_bar_phase: null,
		hold: null,
		// LINKCTX-01: no session has run, so there is no audio clock to explain yet.
		audio_clock: null
	};
}
