/**
 * LIBWS-04 / LIBWS-06: the Crate Desk's audio and deck hand-off.
 *
 * Preview plays through library-preview-player.ts (its own short-lived
 * AudioContext, never the Gig engine). A load to deck N leaves Library mode
 * for Gig with the track in the deck's deep-link slot (`/performance?dN=`),
 * which the Gig route's session restore loads on arrival: Library mode itself
 * still builds no deck.
 */

import { libraryAudioLoadRefusal } from '$lib/components/rb/browser/browser-row-wire';
import type { BrowserRow } from '$lib/components/rb/browser/pane-contract.svelte';
import { pushToast } from '$lib/stores.svelte';
import type { LibraryPreviewPlayer } from './library-preview-player';
import { libraryPreview, lightPlayer as player } from '$lib/player/light-player.svelte';
import type { CarriedPreview } from './preview-other-label';
import { carryPlaybackFor, registerCarryPlayback, takeCarryToStart } from '$lib/rb/gig-engine-park';

export { libraryPreview };

/** The track Gig last handed to the light player (PERFMODE-16526), so the
 * preview bar can name it: the DJ never selected it in Library. */
export const gigCarriedPreview: CarriedPreview = $state({ stable_id: null, title: null });

type DeckId = 1 | 2 | 3 | 4;

/** The row facts a refusal needs: BrowserPanel's LoadableRow, the same ones a Gig deck load reads. */
export type LibraryAudioRow = Pick<BrowserRow, 'stable_id' | 'file_exists' | 'is_streaming'> & {
	rb_meta?: BrowserRow['rb_meta'];
	file_availability?: BrowserRow['file_availability'];
	file_path?: string | null;
};

/** Null when the row has local audio, else the reason (toasted by callers). */
export function libraryAudioRefusal(row: LibraryAudioRow): string | null {
	const refusal = libraryAudioLoadRefusal(row);
	return refusal === null ? null : refusal.replace(/^cannot load: /, '');
}

/** Play `row` from `ratio` (a strip click, or 0 for a double-click). */
export function previewLibraryRow(row: LibraryAudioRow, ratio = 0): void {
	const refusal = libraryAudioRefusal(row);
	if (refusal !== null) {
		pushToast(`preview: ${refusal}`, 'error');
		return;
	}
	void player.play(row.stable_id, ratio);
}

/** The preview bar's Play/Pause button. */
export function toggleLibraryPreview(row: LibraryAudioRow): void {
	const refusal = libraryAudioRefusal(row);
	if (refusal !== null) {
		pushToast(`preview: ${refusal}`, 'error');
		return;
	}
	void player.toggle(row.stable_id);
}

export function stopLibraryPreview(): void {
	player.stop();
}

/** The same player the bar drives, for the agent IPC (library-preview-ipc.ts). */
export const libraryPreviewPlayer: LibraryPreviewPlayer = player;

/** The Gig route with `stable_id` in deck `deck`'s deep-link slot. */
export function gigDeckLoadHref(stable_id: string, deck: DeckId): string {
	const params = new URLSearchParams();
	params.set(`d${deck}`, stable_id);
	return `/performance?${params.toString()}`;
}

/**
 * PERFMODE-16122: Library's mount continues the track Gig's master deck was
 * playing, from where it was, through this player (no EQ, FX or stems), and
 * registers the read-back a return to Gig uses to pick it up again.
 */
export function startGigCarryInLibrary(): void {
	const carry = takeCarryToStart();
	if (carry === null) return;
	gigCarriedPreview.stable_id = carry.stable_id;
	gigCarriedPreview.title = carry.title ?? null;
	const ownsCarry = (): boolean => player.snapshot().stable_id === carry.stable_id;
	registerCarryPlayback({
		stable_id: carry.stable_id,
		read: () => {
			if (!ownsCarry()) return { position_ms: carry.position_ms, playing: false };
			const now = player.snapshot();
			return {
				position_ms: now.position_ms,
				playing: now.status === 'playing' || now.status === 'loading'
			};
		},
		stop: () => {
			if (ownsCarry()) player.stop();
		}
	});
	// PERFMODE-16526: Gig's handover may already have the light player playing
	// the carried track at the room's position; replaying it would jump back.
	const held = player.snapshot();
	if (
		held.stable_id === carry.stable_id &&
		(held.status === 'playing' || held.status === 'loading')
	)
		return;
	void player.play(carry.stable_id, carry.position_ms / carry.duration_ms);
}

/**
 * The desk is going (its destroy stops the preview before Gig mounts): fix the
 * carried track's read-back at this moment, still advancing while it was
 * playing, so the return to Gig picks it up where the room heard it.
 */
export function freezeGigCarryPlayback(): void {
	const live =
		libraryPreview.stable_id === null ? null : carryPlaybackFor(libraryPreview.stable_id);
	if (live === null) return;
	const at = live.read();
	const frozenAtMs = performance.now();
	registerCarryPlayback({
		stable_id: live.stable_id,
		read: () => ({
			position_ms: at.playing ? at.position_ms + (performance.now() - frozenAtMs) : at.position_ms,
			playing: at.playing
		}),
		stop: () => {}
	});
}
