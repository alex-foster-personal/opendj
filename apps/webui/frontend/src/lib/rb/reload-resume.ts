/**
 * RESCUE-07: a /performance reload that interrupted playing decks offers a
 * one-click resume instead of landing silently stopped.
 *
 * SETUP-12768 (#11423): finishing setup on the host route without a navigation
 * is not a reload. The overlay calls `dismissReloadResume()` when
 * `shouldNavigateSetupDoor()` is false so an earlier partial navigation cannot
 * surface the banner after Start playing.
 *
 * Pure half: decides WHICH decks to offer and in what order. The reactive
 * holder (reload-resume.svelte.ts) owns the banner's lifetime and the click.
 *
 * Why a click and not an automatic start: a plain reload is not a Gig rescue
 * (RESCUE-02 is Gig-posture only), and the browser refuses to start audio on a
 * freshly loaded page until the user interacts with it. Mon 5 Oct 2026 on the
 * silver preview a hard reload mid-play left every deck stopped with AutoPlay
 * still ON, no master, and nothing on screen saying so.
 */
import type { DeckId } from '$lib/rb/deck-id';
import type { PerformanceSessionSnapshot } from '$lib/rb/performance-session-snapshot';

const DECK_IDS: readonly DeckId[] = [1, 2, 3, 4];

/** Same 10 min window as RESCUE-02 play resume: older than that, the set has moved on. */
export const RELOAD_RESUME_WINDOW_MS = 10 * 60 * 1000;

/**
 * RESCUE-16276: the shell reloads the page with this query after it restarted
 * an engine that died or stopped answering. Those decks stopped because the
 * engine failed, not because anyone reloaded, so the page starts them again
 * itself (Electron needs no click to start audio) while the saved session is
 * this fresh; older, it offers the click as for any reload.
 */
export const ENGINE_RESTART_RESUME_WINDOW_MS = 2 * 60 * 1000;

export function isEngineRestartReload(search: string): boolean {
	return new URLSearchParams(search).get('resume') === 'engine-restart';
}

export type ReloadResumeAction = 'none' | 'offer' | 'play';

export function reloadResumeAction(input: {
	offer: ReloadResumeOffer | null;
	engine_restart: boolean;
	now_ms: number;
}): ReloadResumeAction {
	if (input.offer === null) return 'none';
	if (
		input.engine_restart &&
		input.now_ms - input.offer.captured_at_ms <= ENGINE_RESTART_RESUME_WINDOW_MS
	) {
		return 'play';
	}
	return 'offer';
}

export interface ReloadResumeOffer {
	/** Decks to start, in order. The first becomes master (play-claim). */
	decks: DeckId[];
	captured_at_ms: number;
}

export function planReloadResumeOffer(input: {
	snapshot: PerformanceSessionSnapshot | null;
	/** Deck state after the session restore ran. */
	decks: Record<DeckId, { stable_id: string | null; playing: boolean }>;
	now_ms: number;
}): ReloadResumeOffer | null {
	const snapshot = input.snapshot;
	if (snapshot === null) return null;
	if (input.now_ms - snapshot.captured_at_ms > RELOAD_RESUME_WINDOW_MS) return null;
	const resumable = DECK_IDS.filter((deckId) => {
		const saved = snapshot.decks[deckId];
		const live = input.decks[deckId];
		return (
			saved.playing === true &&
			saved.stable_id !== null &&
			live.stable_id === saved.stable_id &&
			!live.playing
		);
	});
	if (resumable.length === 0) return null;
	const master = snapshot.master_deck ?? null;
	const ordered =
		master !== null && resumable.includes(master)
			? [master, ...resumable.filter((deckId) => deckId !== master)]
			: resumable;
	return { decks: ordered, captured_at_ms: snapshot.captured_at_ms };
}

/** SETREC-15677: what the start-up restore does with a recording a restart
 *  closed. Restored session: ask "Continue recording from where you were?".
 *  No restored session: Stop, so nothing records by itself. */
export type RecordingContinueAction = 'none' | 'ask' | 'stop';

export function recordingContinueAction(input: {
	pending: boolean;
	session_restored: boolean;
}): RecordingContinueAction {
	if (!input.pending) return 'none';
	return input.session_restored ? 'ask' : 'stop';
}

/** Grep-stable console line for the offer (and the hunt collector). */
export function reloadResumeOfferMessage(offer: ReloadResumeOffer, autoPlayOn: boolean): string {
	const decks = offer.decks.join(',');
	const autoplay = autoPlayOn ? '; AutoPlay is ON and cannot arm until a deck plays' : '';
	return `[reload-resume] ${offer.decks.length} deck(s) (${decks}) were playing before reload and are stopped; click Resume to start them${autoplay}`;
}
