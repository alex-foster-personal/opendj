import { isInboxPlaylistId } from './inbox-id';
import type { PaneTabInfo } from './PaneTabs.svelte';

/**
 * #16186: a pane tab names its playlist by the LIVE playlist row, so a rename
 * shows at once; the title cached at pane load is only for panes with no
 * playlist row (All Tracks and other pseudo sources).
 */
export function paneTabTitle(
	playlistId: string | null,
	cachedTitle: string,
	playlists: readonly { playlist_id: string; name: string }[]
): string {
	if (playlistId === null) return 'blank list';
	if (isInboxPlaylistId(playlistId)) return 'Inbox - tracks not yet in a playlist';
	return playlists.find((p) => p.playlist_id === playlistId)?.name ?? cachedTitle;
}

/** The pane header's title, hydration count and tab controls share one projection. */
export function paneTabInfo(
	pane: {
		playlist_id: string | null;
		title: string;
		loading: boolean;
		rows: readonly unknown[];
		sticky: boolean;
	},
	playlists: readonly { playlist_id: string; name: string }[]
): PaneTabInfo {
	return {
		title: paneTabTitle(pane.playlist_id, pane.title, playlists),
		count: pane.playlist_id === null || pane.loading ? null : pane.rows.length,
		loading: pane.loading,
		sticky: pane.sticky,
		ephemeral: pane.playlist_id === null
	};
}
