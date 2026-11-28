/**
 * Browser IPC for Trackify listening mode (agent parity, PERFMODE-15).
 */
import {
	clearTrackifyQueue,
	e2eForceTrackifyLoad,
	enqueueTrackify,
	readTrackifyAutoplayState,
	removeFromTrackifyQueue,
	requestTrackifyPlayNow,
	requestTrackifyPrevious,
	requestTrackifySkipNext,
	setTrackifyShuffleMode
} from '$lib/rb/trackify-autoplay.svelte';
import {
	e2ePrimeTrackifyFeed,
	readTrackifyFeedSnapshot,
	selectTrackifyFeedScope
} from '$lib/rb/trackify-feed.svelte';
import { isTrackifyShuffleMode, TRACKIFY_SHUFFLE_MODES } from '$lib/rb/trackify-queue';
import type { AutoPlayTrackRow } from '$lib/rb/auto-play-chain';
import { setAutoPlayEnabled, uiPrefs } from '$lib/rb/prefs.svelte';
import { readPlayerDeck, seekPlayerDeck, setPlayerPlaying } from '$lib/player/player-deck.svelte';

interface TrackifyBrowserIpc {
	version: 1;
	query(): ReturnType<typeof readTrackifyAutoplayState> & {
		deck: ReturnType<typeof readTrackifyAutoplayState>['deck'] & { loading: boolean };
		feed_epoch: number;
		feed_scope: string;
	};
	skip_next(): ReturnType<typeof readTrackifyAutoplayState>;
	/** PLAY-16457: restart past 3 s, else the previous track. */
	skip_previous(): Promise<ReturnType<typeof readTrackifyAutoplayState>>;
	/** PLAY-16457: play a track of the current feed now. */
	play_track(stableId: unknown): ReturnType<typeof readTrackifyAutoplayState>;
	/** PERFMODE-16543: the Play/Pause button; resolves once the light player plays or pauses. */
	set_playing(playing: unknown): Promise<ReturnType<typeof readTrackifyAutoplayState>>;
	/** PERFMODE-16543: move the playing track's playhead (ms). */
	seek(positionMs: unknown): Promise<ReturnType<typeof readTrackifyAutoplayState>>;
	queue_add(stableId: unknown): ReturnType<typeof readTrackifyAutoplayState>;
	queue_remove(stableId: unknown): ReturnType<typeof readTrackifyAutoplayState>;
	queue_clear(): ReturnType<typeof readTrackifyAutoplayState>;
	/** 'off' (in order), 'shuffle', or 'smart' (harmonic and tempo fit). */
	set_shuffle(mode: unknown): ReturnType<typeof readTrackifyAutoplayState>;
	/** Feed from a playlist id, or 'all' for All Tracks; resolves once the feed holds it. */
	select_playlist(playlistId: unknown, name?: unknown): Promise<ReturnType<typeof readTrackifyAutoplayState>>;
	/** PLAY-18: `false` needs `byUser: true` (a person asked); without it the off is not applied. */
	toggle_autoplay(enabled: unknown, byUser?: unknown): ReturnType<typeof readTrackifyAutoplayState>;
	e2e_prime_feed?(rows: readonly AutoPlayTrackRow[]): ReturnType<typeof readTrackifyAutoplayState>;
	e2e_force_load?(stableId: string): Promise<ReturnType<typeof readTrackifyAutoplayState>>;
}

declare global {
	interface Window {
		musicDjToolsTrackify?: TrackifyBrowserIpc;
	}
}

function _query() {
	const feed = readTrackifyFeedSnapshot();
	const state = readTrackifyAutoplayState();
	return Object.freeze({
		...state,
		// #16213: agents see the carried track still loading, as the Player UI does.
		deck: { ...state.deck, loading: readPlayerDeck().loading },
		feed_epoch: feed.epoch,
		feed_scope: feed.scope
	});
}

export function installTrackifyBrowserIpc(): () => void {
	if (typeof window === 'undefined') throw new Error('Trackify IPC requires a browser window');
	if (window.musicDjToolsTrackify !== undefined) throw new Error('Trackify IPC is already installed');
	const ipc: TrackifyBrowserIpc = Object.freeze({
		version: 1 as const,
		query: () => _query(),
		skip_next: () => {
			requestTrackifySkipNext();
			return _query();
		},
		skip_previous: async () => {
			await requestTrackifyPrevious();
			return _query();
		},
		play_track: (stableId: unknown) => {
			requestTrackifyPlayNow(stableId);
			return _query();
		},
		set_playing: async (playing: unknown) => {
			if (typeof playing !== 'boolean') throw new TypeError('set_playing expects a boolean');
			await setPlayerPlaying(playing);
			return _query();
		},
		seek: async (positionMs: unknown) => {
			if (typeof positionMs !== 'number' || !Number.isFinite(positionMs) || positionMs < 0) {
				throw new TypeError('seek expects a position in ms');
			}
			await seekPlayerDeck(positionMs);
			return _query();
		},
		queue_add: (stableId: unknown) => {
			enqueueTrackify(stableId);
			return _query();
		},
		queue_remove: (stableId: unknown) => {
			removeFromTrackifyQueue(stableId);
			return _query();
		},
		queue_clear: () => {
			clearTrackifyQueue();
			return _query();
		},
		set_shuffle: (mode: unknown) => {
			if (!isTrackifyShuffleMode(mode)) {
				throw new TypeError(`set_shuffle expects one of ${TRACKIFY_SHUFFLE_MODES.join(', ')}`);
			}
			setTrackifyShuffleMode(mode);
			return _query();
		},
		select_playlist: async (playlistId: unknown, name: unknown = '') => {
			if (typeof playlistId !== 'string' || playlistId === '') {
				throw new TypeError("select_playlist expects a playlist id, or 'all'");
			}
			if (typeof name !== 'string') throw new TypeError('select_playlist name must be a string');
			await selectTrackifyFeedScope(
				playlistId === 'all'
					? { playlist_id: 'all', name: name || 'All Tracks', kind: 'all_tracks' }
					: { playlist_id: playlistId, name: name || playlistId, kind: 'playlist' }
			);
			return _query();
		},
		toggle_autoplay: (enabled: unknown, byUser: unknown = false) => {
			if (typeof enabled !== 'boolean') {
				throw new TypeError('toggle_autoplay expects a boolean');
			}
			if (typeof byUser !== 'boolean') {
				throw new TypeError('toggle_autoplay byUser must be boolean');
			}
			// PLAY-18: only a user turns AutoPlay off; an off without that is
			// not applied, as on the performance IPC bridge.
			if (!enabled && !byUser) {
				console.warn(
					`[autoplay] AutoPlay off without user provenance not applied, AutoPlay stays ${uiPrefs.auto_play_enabled ? 'on' : 'off'} (PLAY-18); caller: window.musicDjToolsTrackify.toggle_autoplay`
				);
				return _query();
			}
			setAutoPlayEnabled(enabled);
			return _query();
		},
		...(import.meta.env.DEV
			? {
					e2e_prime_feed: (rows: readonly AutoPlayTrackRow[]) => {
						e2ePrimeTrackifyFeed(rows);
						return _query();
					},
					e2e_force_load: async (stableId: string) => {
						if (typeof stableId !== 'string' || stableId === '') {
							throw new TypeError('e2e_force_load expects a non-empty stable_id');
						}
						await e2eForceTrackifyLoad(stableId);
						return _query();
					}
				}
			: {})
	});
	window.musicDjToolsTrackify = ipc;
	return () => {
		if (window.musicDjToolsTrackify !== ipc) {
			throw new Error('Trackify IPC ownership changed before cleanup');
		}
		delete window.musicDjToolsTrackify;
	};
}
