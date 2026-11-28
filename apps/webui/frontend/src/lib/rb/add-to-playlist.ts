import type { PlaylistNode } from '$lib/rb/library-types';
import { addPlaylistItems, DEFAULT_PLAYLIST_NAME } from '$lib/rb/playlist-write';
import { isInboxPlaylistId } from '$lib/components/rb/browser/inbox-id';

export const PLAYLIST_PICKER_SEARCH_THRESHOLD = 15;

export async function appendTracksToPlaylist(
	playlistId: string,
	stableIds: string[]
): Promise<void> {
	if (stableIds.length === 0) {
		throw new Error('select at least one track first');
	}
	await addPlaylistItems(playlistId, stableIds);
}

/** The selected ids in the table's row order, each once; ids not in `rows` keep their place after. */
export function idsInTableOrder(rows: readonly { stable_id: string }[], ids: readonly string[]): string[] {
	const wanted = new Set(ids);
	const ordered = [...new Set(rows.map((row) => row.stable_id).filter((id) => wanted.has(id)))];
	const listed = new Set(ordered);
	return [...ordered, ...ids.filter((id) => !listed.has(id))];
}

export interface PlaylistFromSelectionDeps {
	create: (name: string) => Promise<string>;
	add: (playlistId: string, stableIds: string[]) => Promise<void>;
	/** Select the new playlist in the tree and start its inline rename. */
	reveal: (playlistId: string) => Promise<void>;
}

/** LIBM-16518: rekordbox Create playlist from selection (mimicked). Returns the new playlist id. */
export async function createPlaylistFromSelection(
	ids: readonly string[],
	rows: readonly { stable_id: string }[],
	deps: PlaylistFromSelectionDeps
): Promise<string> {
	if (ids.length === 0) throw new Error('select at least one track first');
	const playlistId = await deps.create(DEFAULT_PLAYLIST_NAME);
	await deps.add(playlistId, idsInTableOrder(rows, ids));
	await deps.reveal(playlistId);
	return playlistId;
}

export function addToPlaylistToastMessage(count: number, playlistName: string): string {
	if (count === 1) return `Added 1 track to "${playlistName}"`;
	return `Added ${count} tracks to "${playlistName}"`;
}

/** Inbox is derived (tracks in no playlist), so Add and Move from it end the same way: no dialog. */
export function playlistDropPlan(sourcePlaylistId: string | null): 'ask' | 'file-from-inbox' {
	return isInboxPlaylistId(sourcePlaylistId) ? 'file-from-inbox' : 'ask';
}

export function inboxFiledToastMessage(count: number): string {
	const noun = count === 1 ? 'track' : 'tracks';
	return `Filed ${count} ${noun}. Inbox lists tracks not in any playlist yet`;
}

export function writablePlaylistNodes(nodes: readonly PlaylistNode[]): PlaylistNode[] {
	return nodes.filter((n) => n.kind === 'playlist' && !isInboxPlaylistId(n.playlist_id));
}

export function filterPlaylistsByName(nodes: readonly PlaylistNode[], query: string): PlaylistNode[] {
	const q = query.trim().toLowerCase();
	if (q === '') return [...nodes];
	return nodes.filter((n) => n.name.toLowerCase().includes(q));
}
