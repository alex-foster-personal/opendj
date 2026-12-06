/**
 * What "Start playing" on setup's Done step does once the wizard has closed
 * (issue #16210): load the first library track into deck 1 and play it, so
 * the button delivers a sound instead of only closing. Setup always runs over
 * the Gig route, where the library preview player has no bar, so a preview
 * there was silent to the user and to every deck read (issue #16296).
 *
 * Dependencies are injected so the rule runs under node:test without a
 * SvelteKit runtime or an AudioContext.
 *
 * Requirements (mini-PRD):
 *   ✔︎ ✅ 🎯 with no deck playing, the first track loads into deck 1 and plays.
 *     [if] Start playing closes setup and nothing plays [then ⛔️] broken
 *   ✔︎ ✅ 🎯 a playing deck is left alone, and the library is not even read
 *     (issue #11423: setup never disturbs a live deck).
 *     [if] Start playing previews over a playing deck [then ⛔️] broken
 *   ✔︎ ✅ 🎯 an empty library plays nothing.
 *     [if] an empty library calls the player [then ⛔️] broken
 */

import type { LibraryAudioRow } from '../library/library-preview.svelte';

export type StartPlayingOutcome = 'played' | 'deck-playing' | 'no-track';

export interface StartPlayingDeps {
	anyDeckPlaying: () => boolean;
	firstTrack: () => Promise<LibraryAudioRow | null>;
	start: (row: LibraryAudioRow) => Promise<void>;
}

type DeckOneCommand =
	{ type: 'load'; deck: 1; stable_id: string } | { type: 'play'; deck: 1; playing: true };

/** Load `stable_id` into deck 1, then press play; play is never pressed after a refused load. */
export async function loadAndPlayDeckOne(
	run: (command: DeckOneCommand) => Promise<{ ok: boolean }>,
	stable_id: string
): Promise<boolean> {
	if (!(await run({ type: 'load', deck: 1, stable_id })).ok) return false;
	return (await run({ type: 'play', deck: 1, playing: true })).ok;
}

export async function playFirstTrackAfterSetup(
	deps: StartPlayingDeps
): Promise<StartPlayingOutcome> {
	if (deps.anyDeckPlaying()) return 'deck-playing';
	const row = await deps.firstTrack();
	if (row === null) return 'no-track';
	await deps.start(row);
	return 'played';
}
