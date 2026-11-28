/**
 * Issue #15626 (R-FOLD-2): the sidebar's folder pins, the `playlist_folder_pins`
 * ui-pref (folder id to pinned open or closed). Read once per page from
 * GET /api/v1/ui-prefs and written with PUT /api/v1/ui-prefs, the same route an
 * agent uses, so a pin survives a reload. A refused write puts the old pins back
 * and rejects, so the chevron never shows a state that was not saved.
 */
import { api, unwrap } from '$lib/api/rb-http';
import { isPageGoingAway } from '$lib/api/lifecycle-abort';
import { pushToast } from '$lib/stores.svelte';

export const playlistFolderPins = $state<{ pins: Record<string, boolean> }>({ pins: {} });

let started = false;

/** Load the stored pins once for the page. Safe to call repeatedly. */
export function ensurePlaylistFolderPinsLoaded(): void {
	if (started) return;
	started = true;
	unwrap(api.GET('/api/v1/ui-prefs', {}))
		.then((body) => {
			playlistFolderPins.pins = { ...(body.playlist_folder_pins ?? {}) };
		})
		.catch((exc: unknown) => {
			if (isPageGoingAway()) return;
			pushToast(`folder pins did not load: ${String(exc)}`, 'error');
		});
}

/** Store the whole pin map. */
export async function savePlaylistFolderPins(next: Record<string, boolean>): Promise<void> {
	const previous = playlistFolderPins.pins;
	playlistFolderPins.pins = next;
	try {
		await unwrap(api.PUT('/api/v1/ui-prefs', { body: { playlist_folder_pins: next } }));
	} catch (error) {
		playlistFolderPins.pins = previous;
		throw error;
	}
}
