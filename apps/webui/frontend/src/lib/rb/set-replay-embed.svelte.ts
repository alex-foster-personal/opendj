/**
 * SETREC-17116: the embeddable replay runtime (`/sets/embed`, replay build only).
 *
 * Loads `replay.json` (+ the optional `tracks.json` sidecar) beside the page or at
 * `?bundle=`, plays the recorded mix from a Blob (static hosts answer Range with 200),
 * and on every animation frame writes the folded frame (`$lib/sets/replay-embed-plan`)
 * into the same `deckStates` / `mixerState` the app's `<Deck>` and `<Mixer>` read.
 * No engine, no daemon, no /api call. `?t=<seconds>` pins a still frame (image compare,
 * poster) and never plays audio.
 */
import { rawAnlz } from '$lib/rb/anlz-raw';
import { deckStates, mixerState } from '$lib/rb/audio-engine.svelte';
import { hotCuesFromSlots } from '$lib/rb/hot-cue-from-anlz';
import { unavailableStemDeckState } from '$lib/rb/stem-graph';
import type { DeckId } from '$lib/rb/deck-slots';
import { parseReplayDoc, replayDecks, type ReplayDoc } from '$lib/sets/replay-bundle';
import {
	EMBED_TRACKS_JSON,
	embedFrameAt,
	parseEmbedTracks,
	type EmbedTracks
} from '$lib/sets/replay-embed-plan';

export const replayEmbed = $state({
	status: 'loading' as 'loading' | 'ready' | 'error',
	error: '',
	title: '',
	t: 0,
	duration_s: 0,
	playing: false,
	decks: [] as DeckId[]
});

let doc: ReplayDoc | null = null;
let tracks: EmbedTracks | null = null;
let audio: HTMLAudioElement | null = null;

function _bundleUrl(search: string, href: string): URL {
	const param = new URLSearchParams(search).get('bundle');
	return new URL(param ?? '/replay.json', href);
}

async function _json(url: URL): Promise<unknown> {
	const res = await fetch(url);
	if (!res.ok) throw new Error(`${url.pathname}: HTTP ${res.status}`);
	return res.json();
}

async function _optionalTracks(base: URL): Promise<EmbedTracks | null> {
	const url = new URL(EMBED_TRACKS_JSON, base);
	const res = await fetch(url);
	if (res.status === 404) return null;
	if (!res.ok) throw new Error(`${url.pathname}: HTTP ${res.status}`);
	return parseEmbedTracks(await res.json());
}

/** Write the frame at mix time t into the stores the real components read. */
export function paintEmbedFrame(t: number): void {
	if (doc === null) return;
	const frame = embedFrameAt(doc, replayEmbed.decks, tracks, t);
	mixerState.crossfader = frame.mixer.crossfader;
	for (const deck of replayEmbed.decks) {
		Object.assign(mixerState.channels[deck], frame.mixer.channels[deck] ?? {});
		const view = frame.decks[deck];
		const st = deckStates[deck];
		if (st.stable_id !== view.stable_id) {
			st.stable_id = view.stable_id;
			st.title = view.title;
			st.artist = view.artist;
			st.bpm = view.bpm;
			st.key = view.key;
			st.duration_ms = view.duration_ms;
			st.anlz = rawAnlz(view.anlz);
			st.anlz_error = view.stable_id !== null && view.anlz === null ? 'not in this replay' : null;
			st.hot_cues = hotCuesFromSlots(view.hot_cue_slots);
			if (view.no_stems_reason !== null) st.stems = unavailableStemDeckState(view.no_stems_reason);
		}
		st.is_master = view.is_master;
		st.position_ms = view.position_ms;
		st.playing = view.playing;
		st.audible = view.playing;
		st.pitch = frame.mixer.tempo[deck] ?? 1;
		for (const [stem, gain] of Object.entries(frame.mixer.stem_gain[deck] ?? {})) {
			const control = st.stems.controls[stem as keyof typeof st.stems.controls];
			if (control !== undefined && gain !== undefined) control.gain = gain;
		}
	}
	replayEmbed.t = t;
}

/** Load the bundle the URL names. Returns a dispose. */
export function installReplayEmbed(search: string, href: string): () => void {
	let disposed = false;
	let raf = 0;
	const pinned = new URLSearchParams(search).get('t');
	void (async () => {
		try {
			const url = _bundleUrl(search, href);
			const parsed = parseReplayDoc(await _json(url));
			tracks = await _optionalTracks(url);
			if (disposed) return;
			doc = parsed;
			replayEmbed.decks = replayDecks(parsed)
				.filter((d): d is DeckId => d >= 1 && d <= 4)
				.slice(0, 2);
			replayEmbed.title = parsed.title;
			replayEmbed.duration_s = parsed.audio.duration_s;
			if (pinned !== null) {
				const t = Number(pinned);
				if (!Number.isFinite(t) || t < 0) throw new Error(`?t=${pinned} is not a time in seconds`);
				paintEmbedFrame(Math.min(t, parsed.audio.duration_s));
				replayEmbed.status = 'ready';
				return;
			}
			const mixUrl = new URL(parsed.audio.file, url);
			const mix = await fetch(mixUrl);
			if (!mix.ok) throw new Error(`${mixUrl.pathname}: HTTP ${mix.status}`);
			audio = new Audio(URL.createObjectURL(await mix.blob()));
			audio.addEventListener('play', () => (replayEmbed.playing = true));
			audio.addEventListener('pause', () => (replayEmbed.playing = false));
			paintEmbedFrame(0);
			replayEmbed.status = 'ready';
			const tick = (): void => {
				if (audio !== null && !audio.paused) paintEmbedFrame(audio.currentTime);
				raf = requestAnimationFrame(tick);
			};
			raf = requestAnimationFrame(tick);
		} catch (error) {
			replayEmbed.error = error instanceof Error ? error.message : String(error);
			replayEmbed.status = 'error';
			console.error(`[replay-embed] ${replayEmbed.error}`);
		}
	})();
	return () => {
		disposed = true;
		cancelAnimationFrame(raf);
		audio?.pause();
	};
}

export function toggleEmbedPlay(): void {
	if (audio === null) return;
	if (audio.paused) void audio.play();
	else audio.pause();
}

export function seekEmbed(t: number): void {
	if (audio === null) {
		paintEmbedFrame(t);
		return;
	}
	audio.currentTime = t;
	paintEmbedFrame(t);
}
