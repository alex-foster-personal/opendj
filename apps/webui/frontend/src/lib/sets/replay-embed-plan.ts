/**
 * SETREC-17116: the pure half of the embeddable replay (`/sets/embed`, replay build).
 *
 * The embed renders the app's real `<Deck>` and `<Mixer>` components with no engine and
 * no daemon, so nothing can dispatch a performance command. Instead the recorded set is
 * folded with the same code the live driver uses (`replayStateAt`, `startingCommands`,
 * `replayCommandFor` from SETREC-17109) and each resulting command is APPLIED to the
 * mixer and deck state the components read. One mapping, two sinks: the live driver
 * sends the command to the engine, the embed writes it into the store.
 *
 * Requirements (mini-PRD):
 *   ? applyMixerCommand: every mixer command the live driver emits lands on the matching
 *     MixerChannelState field; anything else is reported as not applied.
 *     [if] {type:'eq', band:'low'} does not change channels[d].eq_low [then ⛔️]
 *     [if] a crossfader command leaves mixerState.crossfader unchanged [then ⛔️]
 *   ? embedMixerAt: the mixer at mix time t is the starting commands then every set event
 *     up to t, so seeking backwards gives the same picture as playing forwards.
 *     [if] embedMixerAt(doc, 5) differs after visiting t=20 first [then ⛔️]
 *   ? embedDeckAt: a deck shows the recorded play's title, artist and position, and the
 *     sidecar track's analysis when the bundle carries one, else no analysis.
 *     [if] a deck with no play at t keeps a stable_id [then ⛔️]
 *     [if] a track missing from tracks.json gets an invented waveform [then ⛔️]
 */
import type { AnlzCue, AnlzData } from '$lib/rb/anlz-types';
import type { DeckId } from '$lib/rb/deck-slots';
import type { MixerChannelState } from '$lib/rb/mixer-types';
import type { PerformanceCommand } from '$lib/rb/performance-ipc-types';
import { replayStateAt, type ControlValue, type DeckView, type ReplayDoc } from './replay-bundle';
import { replayCommandFor, startingCommands } from './replay-live-plan';

export const EMBED_TRACKS_JSON = 'tracks.json';
export const EMBED_TRACKS_KIND = 'open_dj.replay_tracks';

/** Per-track facts the embed cannot fetch from a library: what the deck header and strip show. */
export interface EmbedTrack {
	title: string | null;
	artist: string | null;
	bpm: number | null;
	key: string | null;
	duration_ms: number | null;
	anlz: AnlzData | null;
	/** The engine's GET /tracks/{id}/hot-cues answer, slot by slot. */
	hot_cues?: { slot: string; cue: AnlzCue | null }[] | null;
	/** The engine's GET /tracks/{id}/stems answer (status + message only matter here). */
	stems?: { status: string; message?: string | null } | null;
}

export interface EmbedTracks {
	kind: typeof EMBED_TRACKS_KIND;
	v: 1;
	tracks: Record<string, EmbedTrack>;
}

export function parseEmbedTracks(raw: unknown): EmbedTracks {
	const doc = raw as Partial<EmbedTracks> | null;
	if (doc === null || typeof doc !== 'object' || doc.kind !== EMBED_TRACKS_KIND || doc.v !== 1) {
		throw new TypeError(`${EMBED_TRACKS_JSON} is not an ${EMBED_TRACKS_KIND} v1 document`);
	}
	if (doc.tracks === undefined || typeof doc.tracks !== 'object' || doc.tracks === null) {
		throw new TypeError(`${EMBED_TRACKS_JSON} has no tracks map`);
	}
	return doc as EmbedTracks;
}

/** The slice of mixer state the replay writes. */
export interface EmbedMixer {
	crossfader: number;
	channels: Record<number, Partial<MixerChannelState>>;
	stem_gain: Record<number, Partial<Record<string, number>>>;
	tempo: Record<number, number>;
}

function emptyMixer(): EmbedMixer {
	return { crossfader: 0.5, channels: {}, stem_gain: {}, tempo: {} };
}

/** Write one live-driver command into the mixer slice; false when the embed has no sink for it. */
export function applyMixerCommand(mixer: EmbedMixer, command: PerformanceCommand): boolean {
	const channel = (deck: number): Partial<MixerChannelState> => (mixer.channels[deck] ??= {});
	switch (command.type) {
		case 'crossfader':
			mixer.crossfader = command.value;
			return true;
		case 'trim':
		case 'filter':
		case 'fader':
			channel(command.deck)[command.type] = command.value;
			return true;
		case 'eq':
			channel(command.deck)[`eq_${command.band}`] = command.value;
			return true;
		case 'assign':
			channel(command.deck).assign = command.assign;
			return true;
		case 'stem_gain':
			(mixer.stem_gain[command.deck] ??= {})[command.stem] = command.value;
			return true;
		case 'tempo':
			mixer.tempo[command.deck] = command.ratio;
			return true;
		default:
			return false;
	}
}

/** The mixer at mix time `t`: starting state, then every recorded set event up to `t`. */
export function embedMixerAt(doc: ReplayDoc, decks: readonly number[], t: number): EmbedMixer {
	const mixer = emptyMixer();
	for (const command of startingCommands(doc, decks)) applyMixerCommand(mixer, command);
	for (const ev of doc.controls) {
		if (ev.t > t) break;
		if (ev.kind !== 'set') continue;
		const command = replayCommandFor(ev.control, ev.value as ControlValue);
		if (command !== null) applyMixerCommand(mixer, command);
	}
	return mixer;
}

/** What one deck shows at mix time t. */
export interface EmbedDeck {
	stable_id: string | null;
	title: string | null;
	artist: string | null;
	bpm: number | null;
	key: string | null;
	duration_ms: number | null;
	position_ms: number;
	playing: boolean;
	anlz: AnlzData | null;
	hot_cue_slots: { slot: string; cue: AnlzCue | null }[];
	/** Null when the track has stems or the bundle does not say; else why it has none. */
	no_stems_reason: string | null;
	/** Set by embedFrameAt: the deck the app would have elected MASTER. */
	is_master: boolean;
	start_t: number | null;
}

/**
 * A deck whose play has ended keeps that track loaded and paused, as the real deck does
 * (the live driver only pauses it); the recorded playhead says where it stopped.
 */
export function heldDeckView(
	doc: ReplayDoc,
	view: DeckView | undefined,
	t: number
): DeckView | undefined {
	if (view === undefined || view.play !== null) return view;
	const last = [...doc.plays].reverse().find((p) => p.deck === view.deck && p.end_t <= t) ?? null;
	return last === null ? view : { ...view, play: last, playing: false };
}

export function embedDeckAt(view: DeckView | undefined, tracks: EmbedTracks | null): EmbedDeck {
	const play = view?.play ?? null;
	if (play === null || play.stable_id === null) {
		return {
			stable_id: null,
			title: null,
			artist: null,
			bpm: null,
			key: null,
			duration_ms: null,
			position_ms: 0,
			playing: false,
			anlz: null,
			hot_cue_slots: [],
			no_stems_reason: null,
			is_master: false,
			start_t: null
		};
	}
	const track = tracks?.tracks[play.stable_id] ?? null;
	return {
		stable_id: play.stable_id,
		title: track?.title ?? play.title,
		artist: track?.artist ?? play.artist,
		bpm: track?.bpm ?? null,
		key: track?.key ?? null,
		duration_ms: track?.duration_ms ?? play.duration_ms,
		position_ms: Math.max(0, view?.positionMs ?? play.track_start_ms),
		playing: view?.playing ?? false,
		anlz: track?.anlz ?? null,
		hot_cue_slots: track?.hot_cues ?? [],
		no_stems_reason:
			track?.stems?.status === 'unavailable'
				? (track.stems.message ?? 'no stems for this track')
				: null,
		is_master: false,
		start_t: play.start_t
	};
}

/** Both halves at once, for the runtime and for tests. */
export function embedFrameAt(
	doc: ReplayDoc,
	decks: readonly DeckId[],
	tracks: EmbedTracks | null,
	t: number
): { mixer: EmbedMixer; decks: Record<number, EmbedDeck> } {
	const state = replayStateAt(doc, t, 0);
	const out: Record<number, EmbedDeck> = {};
	for (const deck of decks)
		out[deck] = embedDeckAt(heldDeckView(doc, state.decks[deck], t), tracks);
	// The app elects the first deck to start playing as MASTER and hands it on when that deck stops.
	const master = decks
		.filter((d) => out[d].playing && out[d].start_t !== null)
		.sort((a, b) => (out[a].start_t ?? 0) - (out[b].start_t ?? 0))[0];
	if (master !== undefined) out[master].is_master = true;
	return { mixer: embedMixerAt(doc, decks, t), decks: out };
}
