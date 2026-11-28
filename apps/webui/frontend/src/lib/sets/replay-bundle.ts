/**
 * Hosted replay (SETREC-13 watch mode): the bundle contract and a pure
 * time-to-state fold. `apps/sets/replay_share.py` writes `replay.json`; the
 * `/sets/watch` page reads `<audio>.currentTime` every frame and asks
 * `replayStateAt` what every control and deck looked like at that moment.
 *
 * No timers, no DOM, no fetch here, so the fold is unit-tested directly.
 * A control with no recorded value stays `undefined`: the page shows it as
 * not captured rather than inventing a resting position.
 */

export const REPLAY_KIND = 'open_dj.replay';
export const REPLAY_SCHEMA_VERSION = 1;
/** How long a trigger (hot cue, beat jump) stays lit after it fires. */
export const TRIGGER_FLASH_S = 0.35;

export type ControlValue = number | boolean | string | Record<string, unknown> | null;

export interface ReplayControlEvent {
	t: number;
	control: string;
	value: ControlValue;
	kind: 'set' | 'trigger';
	deck: number | null;
}

export interface ReplayPlay {
	deck: number;
	stable_id: string | null;
	title: string;
	artist: string;
	start_t: number;
	end_t: number;
	track_start_ms: number;
	duration_ms: number | null;
	inferred: boolean;
}

export interface ReplayWaveform {
	hop_s: number;
	low: number[];
	mid: number[];
	high: number[];
}

export interface ReplayDoc {
	kind: typeof REPLAY_KIND;
	v: typeof REPLAY_SCHEMA_VERSION;
	title: string;
	created_at: string;
	audio: { file: string; duration_s: number; set_offset_s: number };
	plays: ReplayPlay[];
	initial: Record<string, ControlValue>;
	controls: ReplayControlEvent[];
	captured_controls: string[];
	waveform: ReplayWaveform;
}

export interface DeckView {
	deck: number;
	play: ReplayPlay | null;
	positionMs: number | null;
	playing: boolean;
	/** True when the playhead comes from the play row (1x speed), not transport events. */
	inferred: boolean;
}

export interface ReplayState {
	t: number;
	values: Record<string, ControlValue>;
	/** Trigger control id -> seconds since it last fired, only while under TRIGGER_FLASH_S. */
	flashing: Record<string, number>;
	decks: Record<number, DeckView>;
	/** The last few events at or before t, newest first, for the event ticker. */
	recent: ReplayControlEvent[];
}

/** Parse and check a fetched replay.json; throws on anything the player cannot honour. */
export function parseReplayDoc(raw: unknown): ReplayDoc {
	if (typeof raw !== 'object' || raw === null) throw new TypeError('replay.json is not an object');
	const doc = raw as Partial<ReplayDoc>;
	if (doc.kind !== REPLAY_KIND)
		throw new TypeError(`replay.json kind must be ${REPLAY_KIND}, got ${String(doc.kind)}`);
	if (doc.v !== REPLAY_SCHEMA_VERSION)
		throw new TypeError(`replay.json v must be ${REPLAY_SCHEMA_VERSION}, got ${String(doc.v)}`);
	if (!doc.audio || typeof doc.audio.file !== 'string' || !(doc.audio.duration_s > 0)) {
		throw new TypeError('replay.json audio must name a file with a positive duration');
	}
	if (!Array.isArray(doc.controls) || !Array.isArray(doc.plays) || !doc.waveform) {
		throw new TypeError('replay.json must carry controls, plays and waveform');
	}
	for (let i = 1; i < doc.controls.length; i++) {
		if (doc.controls[i].t < doc.controls[i - 1].t) {
			throw new RangeError(`replay.json controls out of order at index ${i}`);
		}
	}
	return doc as ReplayDoc;
}

/** Index of the last event with `t <= time`, or -1. */
export function lastIndexAtOrBefore(events: readonly { t: number }[], time: number): number {
	let lo = 0;
	let hi = events.length - 1;
	let found = -1;
	while (lo <= hi) {
		const mid = (lo + hi) >> 1;
		if (events[mid].t <= time) {
			found = mid;
			lo = mid + 1;
		} else hi = mid - 1;
	}
	return found;
}

const DECK_TRANSPORT = /^deck\.(\d)\.(play|seek_ms|tempo)$/;

function _transportDeck(doc: ReplayDoc, deck: number, upto: number, t: number): DeckView | null {
	let playing: boolean | null = null;
	let anchorT = 0;
	let anchorMs: number | null = null;
	let tempo = 1;
	for (let i = 0; i <= upto; i++) {
		const ev = doc.controls[i];
		const m = DECK_TRANSPORT.exec(ev.control);
		if (m === null || Number(m[1]) !== deck) continue;
		if (anchorMs !== null && playing) anchorMs += (ev.t - anchorT) * 1000 * tempo;
		anchorT = ev.t;
		if (m[2] === 'play') playing = ev.value === true;
		else if (m[2] === 'seek_ms' && typeof ev.value === 'number') anchorMs = ev.value;
		else if (m[2] === 'tempo' && typeof ev.value === 'number' && ev.value > 0) tempo = ev.value;
	}
	if (playing === null || anchorMs === null) return null;
	const positionMs = anchorMs + (playing ? (t - anchorT) * 1000 * tempo : 0);
	const play = doc.plays.find((p) => p.deck === deck && p.start_t <= t && t < p.end_t) ?? null;
	return { deck, play, positionMs, playing, inferred: false };
}

function _inferredDeck(doc: ReplayDoc, deck: number, t: number): DeckView {
	const play = doc.plays.find((p) => p.deck === deck && p.start_t <= t && t < p.end_t) ?? null;
	if (play === null) {
		const last = [...doc.plays].reverse().find((p) => p.deck === deck && p.end_t <= t) ?? null;
		const upcoming = doc.plays.find((p) => p.deck === deck && p.start_t > t) ?? null;
		const shown = last ?? upcoming;
		return { deck, play: shown, positionMs: null, playing: false, inferred: true };
	}
	return {
		deck,
		play,
		positionMs: play.track_start_ms + (t - play.start_t) * 1000,
		playing: true,
		inferred: true
	};
}

/** Every deck the bundle mentions, sorted. */
export function replayDecks(doc: ReplayDoc): number[] {
	const decks = new Set<number>(doc.plays.map((p) => p.deck));
	for (const ev of doc.controls) if (ev.deck !== null) decks.add(ev.deck);
	if (decks.size === 0) return [1, 2];
	return [...decks].sort((a, b) => a - b);
}

/** Fold the bundle up to `t` seconds of the mix. */
export function replayStateAt(doc: ReplayDoc, t: number, recentCount = 6): ReplayState {
	const upto = lastIndexAtOrBefore(doc.controls, t);
	const values: Record<string, ControlValue> = { ...doc.initial };
	const flashing: Record<string, number> = {};
	for (let i = 0; i <= upto; i++) {
		const ev = doc.controls[i];
		if (ev.kind === 'set') values[ev.control] = ev.value;
		else {
			const age = t - ev.t;
			if (age < TRIGGER_FLASH_S) flashing[ev.control] = age;
		}
	}
	const decks: Record<number, DeckView> = {};
	for (const deck of replayDecks(doc)) {
		decks[deck] = _transportDeck(doc, deck, upto, t) ?? _inferredDeck(doc, deck, t);
	}
	const recent = doc.controls.slice(Math.max(0, upto - recentCount + 1), upto + 1).reverse();
	return { t, values, flashing, decks, recent };
}

/** A 0..1 knob or fader value, or null when the control was never captured. */
export function unitValue(values: Record<string, ControlValue>, control: string): number | null {
	const v = values[control];
	return typeof v === 'number' && Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : null;
}

export function formatClock(seconds: number): string {
	const s = Math.max(0, Math.floor(seconds));
	return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}
