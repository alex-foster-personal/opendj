/**
 * OJ3: a set tab OJ asked to show. The playlist's set tabs (PlaylistSetTabs.svelte) pick it once
 * that playlist is on screen and the set is in its list, then clear it.
 */
export const ojSetRequest = $state<{ current: { playlistId: string; setId: number } | null }>({
	current: null
});

export function requestOjSet(playlistId: string, setId: number): void {
	ojSetRequest.current = { playlistId, setId };
}
