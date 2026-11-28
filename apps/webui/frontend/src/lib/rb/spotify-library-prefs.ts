/**
 * Spotify source-panel pin/recent setters (#315). Split out of
 * prefs.svelte.ts the same way level-calibration-prefs.ts splits R/M
 * capture. Pins and recents stay in localStorage under spotifyPreferenceKey
 * (#9685); the shrink choice is also written to ui-prefs, so PUT /api/v1/ui-prefs
 * reads and changes it too.
 */
import type { SpotifyLibraryPref } from './prefs-types';
import { prependRecentId, spotifyPreferenceKey, togglePinnedId } from './spotify-playlist-rank';

export interface SpotifyLibraryPrefsState {
	spotify_library: SpotifyLibraryPref;
}

export function makeSpotifyLibrarySetters(
	state: SpotifyLibraryPrefsState,
	persist: () => void,
	sync: (patch: { spotify_shrink_main_for_player: boolean }) => void
): {
	toggleSpotifyPinned(playlistId: string): void;
	rememberSpotifyRecent(playlistId: string): void;
	adoptSpotifyPreferenceKeys(moves: ReadonlyMap<string, string>): void;
	setSpotifyShrinkMain(shrink: boolean): void;
} {
	function toggleSpotifyPinned(playlistId: string): void {
		const key = spotifyPreferenceKey(playlistId);
		const next = togglePinnedId(state.spotify_library.pinned_ids, key);
		if (next === state.spotify_library.pinned_ids) return;
		state.spotify_library = { ...state.spotify_library, pinned_ids: next };
		persist();
	}

	function rememberSpotifyRecent(playlistId: string): void {
		const key = spotifyPreferenceKey(playlistId);
		const next = prependRecentId(state.spotify_library.recent_ids, key);
		if (next === state.spotify_library.recent_ids) return;
		state.spotify_library = { ...state.spotify_library, recent_ids: next };
		persist();
	}

	/** #9685: rewrite stored ids through `moves` (old id -> stable key), keeping
	 * order and the first of any duplicates; writes only when something moved. */
	function adoptSpotifyPreferenceKeys(moves: ReadonlyMap<string, string>): void {
		const lib = state.spotify_library;
		if (![...lib.pinned_ids, ...lib.recent_ids].some((id) => moves.has(id))) return;
		const move = (ids: readonly string[]) => [...new Set(ids.map((id) => moves.get(id) ?? id))];
		state.spotify_library = {
			...lib,
			pinned_ids: move(lib.pinned_ids),
			recent_ids: move(lib.recent_ids)
		};
		persist();
	}

	function setSpotifyShrinkMain(shrink: boolean): void {
		if (state.spotify_library.shrink_main_for_player === shrink) return;
		state.spotify_library = { ...state.spotify_library, shrink_main_for_player: shrink };
		persist();
		sync({ spotify_shrink_main_for_player: shrink });
	}

	return {
		toggleSpotifyPinned,
		rememberSpotifyRecent,
		adoptSpotifyPreferenceKeys,
		setSpotifyShrinkMain
	};
}
