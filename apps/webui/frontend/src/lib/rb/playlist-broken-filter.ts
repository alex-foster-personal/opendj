/**
 * Pure hide-broken playlist predicates (issue #3534).
 *
 * Threshold is server-owned (GET /api/v1/settings); callers pass the hydrated
 * min playable-track count. No Svelte runes so unit tests can import this file.
 */

export type PlaylistAvailability = {
	available_count: number;
	track_count: number;
	/** GET /api/v1/playlists row kind; a folder holds no tracks of its own. */
	kind?: 'folder' | 'playlist' | 'set';
};

export type PlaylistWithId = PlaylistAvailability & { playlist_id: string };

/**
 * True when the Broken filter should hide or dim this playlist.
 *
 * Policy (issue #3534): hide when playable count is below the server floor.
 * Replaces the old ratio rule (available_count / track_count < 0.3) which hid
 * large playlists that still had many usable tracks.
 */
export function playlistMostlyBroken(availableCount: number, minVisibleTracks: number): boolean {
	if (availableCount < 0) return false;
	return availableCount < minVisibleTracks;
}

/** The Broken filter's verdict on one summary row: a folder is never broken
 * (it holds lists, not tracks), so hiding it would strand its lists at the root. */
export function summaryMostlyBroken(
	playlist: PlaylistAvailability,
	minVisibleTracks: number
): boolean {
	if (playlist.kind === 'folder') return false;
	return playlistMostlyBroken(playlist.available_count, minVisibleTracks);
}

export function isPlaylistVisibleWithBrokenFilter(
	playlist: PlaylistAvailability,
	hideBrokenLinks: boolean,
	minVisibleTracks: number,
	withinCreateGrace: boolean
): boolean {
	if (!hideBrokenLinks) return true;
	if (withinCreateGrace) return true;
	return !summaryMostlyBroken(playlist, minVisibleTracks);
}

export function countHiddenBrokenPlaylists(
	playlists: PlaylistWithId[],
	hideBrokenLinks: boolean,
	minVisibleTracks: number,
	isWithinCreateGrace: (playlistId: string) => boolean
): number {
	if (!hideBrokenLinks) return 0;
	return playlists.filter(
		(p) => !isWithinCreateGrace(p.playlist_id) && summaryMostlyBroken(p, minVisibleTracks)
	).length;
}
