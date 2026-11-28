/**
 * PERFMODE-16543: Player view's one deck, played by the shared light player
 * instead of the Gig engine. It reads like the slice of a Gig deck that
 * Player uses (track, title, artist, BPM, key, duration, playing, position),
 * so AutoPlay's next-track choice and the Player UI are unchanged, but it
 * builds no deck graph, mixer or FX: in Player only the light player runs.
 */
import { getTrack } from '$lib/api';
import { lightPlayer, libraryPreview } from '$lib/player/light-player.svelte';
import type { TrackifyDeckPort } from '$lib/rb/trackify-autoplay.svelte';

export interface PlayerDeckState {
	stable_id: string | null;
	title: string | null;
	artist: string | null;
	bpm: number | null;
	key: string | null;
	duration_ms: number | null;
	playing: boolean;
	/** #16213: the track is decoding or waiting for its start instant; its position is not known yet. */
	loading: boolean;
}

/** Track facts fetched for the held track; null until they arrive. */
const _meta: Pick<PlayerDeckState, 'title' | 'artist' | 'bpm' | 'key'> & {
	stable_id: string | null;
} = $state({ stable_id: null, title: null, artist: null, bpm: null, key: null });

async function _loadMeta(stable_id: string): Promise<void> {
	if (_meta.stable_id === stable_id) return;
	_meta.stable_id = stable_id;
	_meta.title = null;
	_meta.artist = null;
	_meta.bpm = null;
	_meta.key = null;
	const { track } = await getTrack(stable_id);
	if (_meta.stable_id !== stable_id) return;
	_meta.title = track.title ?? null;
	_meta.artist = track.artist ?? null;
	_meta.bpm = track.bpm ?? null;
	_meta.key = track.key ?? null;
}

/** The deck as Player reads it. Reactive: reads the light player's published snapshot. */
export function readPlayerDeck(): PlayerDeckState {
	const held = libraryPreview.stable_id;
	const own = held !== null && _meta.stable_id === held;
	return {
		stable_id: held,
		title: own ? _meta.title : null,
		artist: own ? _meta.artist : null,
		bpm: own ? _meta.bpm : null,
		key: own ? _meta.key : null,
		duration_ms:
			held !== null && libraryPreview.duration_ms > 0 ? libraryPreview.duration_ms : null,
		// A track still decoding (or adopted, waiting for its start instant) counts
		// as playing, so AutoPlay does not pick another over it.
		playing: libraryPreview.status === 'playing' || libraryPreview.status === 'loading',
		loading: held !== null && libraryPreview.status === 'loading'
	};
}

/** Playhead in ms (the light player's audio clock, published at 10 Hz). */
export function playerDeckPositionMs(): number {
	return libraryPreview.position_ms;
}

/** Load `stable_id` and play it from `ratio` (0..1); settles once it plays or fails. */
export async function playPlayerTrack(stable_id: string, ratio = 0): Promise<void> {
	const meta = _loadMeta(stable_id);
	await lightPlayer.play(stable_id, ratio);
	const after = lightPlayer.snapshot();
	if (after.status === 'error') throw new Error(after.error ?? `could not play ${stable_id}`);
	await meta;
}

/** Take over a track the light player already plays (a Gig handover). */
export function adoptPlayingTrack(stable_id: string): Promise<void> {
	return _loadMeta(stable_id);
}

/** Play/Pause from the Player UI or its agent handle. */
export async function setPlayerPlaying(playing: boolean): Promise<void> {
	const snap = lightPlayer.snapshot();
	if (snap.stable_id === null) throw new Error('no track loaded - nothing to play');
	if (!playing) {
		lightPlayer.pause();
		return;
	}
	if (snap.status === 'playing' || snap.status === 'loading') return;
	const ratio = snap.duration_ms > 0 ? snap.position_ms / snap.duration_ms : 0;
	await lightPlayer.play(snap.stable_id, Math.min(1, ratio));
}

/** Move the playing track's playhead to `position_ms` (agents and e2e). */
export async function seekPlayerDeck(position_ms: number): Promise<void> {
	const snap = lightPlayer.snapshot();
	if (snap.stable_id === null || snap.duration_ms <= 0)
		throw new Error('no track loaded - nothing to seek');
	if (snap.status !== 'playing')
		throw new Error(`seek needs a playing track (it is ${snap.status})`);
	await lightPlayer.play(snap.stable_id, Math.max(0, Math.min(1, position_ms / snap.duration_ms)));
}

/** Leaving Player: stop and release the light player's audio. */
export function stopPlayerDeck(): void {
	lightPlayer.stop();
}

/** AutoPlay's deck in Player view: the light player, never the Gig engine. */
export const trackifyLightDeckPort: TrackifyDeckPort = {
	read: () => {
		const deck = readPlayerDeck();
		return {
			stable_id: deck.stable_id,
			playing: deck.playing,
			position_ms: playerDeckPositionMs(),
			duration_ms: deck.duration_ms,
			key: deck.key,
			bpm: deck.bpm
		};
	},
	unload: async () => stopPlayerDeck(),
	load: (stable_id) => playPlayerTrack(stable_id, 0),
	play: () => setPlayerPlaying(true),
	restart: async () => {
		const held = lightPlayer.snapshot().stable_id;
		if (held === null) throw new Error('no track loaded - nothing to restart');
		await playPlayerTrack(held, 0);
	}
};
