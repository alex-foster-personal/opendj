/**
 * AUTOPLAY-16274: the `autoplay_set` command. Reads the Set and its playlist,
 * makes the Set Auto DJ's feed (its entries, its order, nothing after its end)
 * and turns Auto DJ on. Loading and playing the first entry stays the caller's
 * step (an order: autoplay_set, then load and play `first_stable_id`).
 */
import type { AutoPlayTrackRow } from '$lib/rb/auto-play-chain';
import type { AutoPlayBrowserRowLike } from '$lib/components/rb/browser/autoplay-browser-feed';
import { autoPlayRowsForSet, type AutoPlaySetLike } from '$lib/rb/autoplay-set-source';

export type AutoPlaySetStartDeps = {
	getSet: (playlistId: string, setId: number) => Promise<AutoPlaySetLike>;
	getPlaylistTracks: (playlistId: string) => Promise<readonly AutoPlayBrowserRowLike[]>;
	install: (set: AutoPlaySetLike, rows: readonly AutoPlayTrackRow[]) => void;
	enable: () => void;
};

export type AutoPlaySetStarted = {
	set_id: number;
	name: string;
	first_stable_id: string;
	count: number;
};

export async function startAutoPlaySet(
	playlistId: string,
	setId: number,
	deps: AutoPlaySetStartDeps
): Promise<AutoPlaySetStarted> {
	const set = await deps.getSet(playlistId, setId);
	if (set.playlist_id !== playlistId) {
		throw new Error(`autoplay_set: set ${setId} belongs to ${set.playlist_id}, not ${playlistId}`);
	}
	const rows = autoPlayRowsForSet(set, await deps.getPlaylistTracks(playlistId));
	deps.install(set, rows);
	deps.enable();
	return { set_id: set.id, name: set.name, first_stable_id: rows[0].stable_id, count: rows.length };
}
