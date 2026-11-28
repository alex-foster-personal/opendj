/** WEBUI-16202: what an admin page says when it has nothing to show,
 * chosen from the page state so the copy names the cause and the next step. */

export interface AdminEmptyState {
	kind: 'no-tracks' | 'no-genres';
	title: string;
	line: string;
	action: string;
}

export function wheelEmptyState(summary: {
	total_tracks: number;
	family_count: number;
}): AdminEmptyState | null {
	if (summary.total_tracks === 0) {
		return {
			kind: 'no-tracks',
			title: 'Your library is empty',
			line: 'The wheel lays out your tracks by genre. Add music to the library first.',
			action: 'Open the Library'
		};
	}
	if (summary.family_count === 0) {
		return {
			kind: 'no-genres',
			title: 'No genres yet',
			line: 'The wheel groups tracks by genre, and none of your tracks has one yet. Fill in the Genre column in the Library, or import a rekordbox collection that has genres, and the wheel draws itself.',
			action: 'Open the Library'
		};
	}
	return null;
}

export function pluginsEmptyLine(catalogUnavailable: boolean): string {
	return catalogUnavailable
		? 'No plugins are available yet. The plugin store has not published a catalog this app can trust.'
		: 'No plugins are available yet. The store lists none.';
}

/** The Playlists grid header counts every card, including the built-in Inbox. */
export function playlistGridSummary(
	playlists: readonly { name: string; vendor: string }[]
): string {
	const count = playlists.length;
	return `${count} ${count === 1 ? 'playlist' : 'playlists'}`;
}
