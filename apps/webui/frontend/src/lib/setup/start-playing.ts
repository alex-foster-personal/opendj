/**
 * What "Start playing" on setup's Done step does once the wizard has closed
 * (issue #16210): play the first library track through the library preview
 * player, so the button delivers a sound instead of only closing.
 *
 * Dependencies are injected so the rule runs under node:test without a
 * SvelteKit runtime or an AudioContext.
 *
 * Requirements (mini-PRD):
 *   ✔︎ ✅ 🎯 with no deck playing, the first track is handed to the preview.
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
	preview: (row: LibraryAudioRow) => void;
}

export async function playFirstTrackAfterSetup(
	deps: StartPlayingDeps
): Promise<StartPlayingOutcome> {
	if (deps.anyDeckPlaying()) return 'deck-playing';
	const row = await deps.firstTrack();
	if (row === null) return 'no-track';
	deps.preview(row);
	return 'played';
}
