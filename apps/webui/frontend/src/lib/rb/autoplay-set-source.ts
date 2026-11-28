/**
 * AUTOPLAY-16274: the Auto DJ feed for a Set (a named, ordered sub-list of a
 * playlist). Pure: a Set's entries in its own order, each carried by the
 * playlist's hydrated row, so key, tempo and file checks match the pane's.
 */
import type { AutoPlayTrackRow } from '$lib/rb/auto-play-chain';
import {
	autoPlayTrackRowsFromBrowser,
	type AutoPlayBrowserRowLike
} from '$lib/components/rb/browser/autoplay-browser-feed';

export type AutoPlaySetLike = {
	id: number;
	playlist_id: string;
	name: string;
	entries: readonly { stable_id: string; position: number }[];
};

/** The Set's rows in Set order; throws when the Set is empty or names a track its playlist lacks. */
export function autoPlayRowsForSet(
	set: AutoPlaySetLike,
	playlistTracks: readonly AutoPlayBrowserRowLike[]
): AutoPlayTrackRow[] {
	if (set.entries.length === 0) throw new Error(`set ${set.id} has no entries to play`);
	const byId = new Map(playlistTracks.map((track) => [track.stable_id, track]));
	const ordered = [...set.entries].sort((a, b) => a.position - b.position);
	const missing = ordered.filter((entry) => !byId.has(entry.stable_id)).map((e) => e.stable_id);
	if (missing.length > 0) {
		throw new Error(
			`set ${set.id}: ${missing.length} entries are not in playlist ${set.playlist_id}: ${missing.join(', ')}`
		);
	}
	return autoPlayTrackRowsFromBrowser(ordered.map((entry) => byId.get(entry.stable_id)!));
}
