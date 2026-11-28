/**
 * SETREC-17109: the pure half of the live replay driver (/performance?replay=...).
 *
 * The runtime (`$lib/rb/set-replay-live.svelte.ts`) owns the clock, the audio
 * element and dispatch. This module only answers two questions, so both are
 * unit-tested without a page:
 *
 *  1. Which mixer command does a recorded control event drive? (`replayCommandFor`)
 *  2. Given where the recorded set says each deck is at mix time t, and what the
 *     real deck holds now, which load / play / seek commands close the gap?
 *     (`planDeckCommands`)
 *
 * Transport ids (`deck.N.play`, `deck.N.seek_ms`, cues) are NOT replayed as events:
 * the decks are reconciled against `replayStateAt`'s deck view instead, so a
 * missed or reordered transport event cannot leave a deck stuck.
 */
import type { CrossfaderAssign, EqBand } from '$lib/rb/mixer-types';
import type { PerformanceCommand } from '$lib/rb/performance-ipc-types';
import type { StemControl } from '$lib/rb/stem-types';
import { TRACK_LOAD_RESET_NEUTRAL } from '$lib/rb/track-load-reset';
import type { ControlValue, DeckView, ReplayControlEvent, ReplayDoc } from './replay-bundle';

export const REPLAY_LIVE_FLAG_ID = 'sets.replay_live';
export const REPLAY_LIVE_PARAM = 'replay';
/** A playing deck further than this from the recorded playhead is re-seeked. */
export const REPLAY_DRIFT_RESEEK_MS = 1500;

type Deck = 1 | 2 | 3 | 4;
const STEMS: readonly StemControl[] = ['vocal', 'instrumental', 'drums', 'bass', 'other'];
const EQ: readonly EqBand[] = ['low', 'mid', 'high'];
const SESSION_ID = /^[A-Za-z0-9_.:-]+$/;

/** Where the bundle lives: a URL/path to a bundle folder, or a recorded session id. */
export function replayBundleBase(param: string): string {
	const value = param.trim();
	if (value.startsWith('/') || /^https?:\/\//.test(value)) {
		return value.endsWith('/') ? value : `${value}/`;
	}
	if (!SESSION_ID.test(value)) {
		throw new Error(
			`replay=${JSON.stringify(param)} is neither a bundle URL nor a recorded session id`
		);
	}
	return `/api/v1/sets/${encodeURIComponent(value)}/replay-live/`;
}

function unit(value: ControlValue): number | null {
	return typeof value === 'number' && Number.isFinite(value)
		? Math.min(1, Math.max(0, value))
		: null;
}

function assignFor(value: ControlValue): CrossfaderAssign | null {
	if (value === 0 || value === 'A') return 'A';
	if (value === 0.5 || value === 'THRU') return 'THRU';
	if (value === 1 || value === 'B') return 'B';
	return null;
}

/**
 * The mixer command one recorded control id + value drives, or null when the live
 * driver does not replay that id. Master volume and master mute stay with the
 * driver in mix-audio mode (the recorded mix is the sound), so they map to null.
 */
export function replayCommandFor(control: string, value: ControlValue): PerformanceCommand | null {
	if (control === 'mixer.crossfader') {
		const v = unit(value);
		return v === null ? null : { type: 'crossfader', value: v };
	}
	const match = /^deck\.([1-4])\.(.+)$/.exec(control);
	if (match === null) return null;
	const deck = Number(match[1]) as Deck;
	const rest = match[2];
	if (rest === 'assign') {
		const assign = assignFor(value);
		return assign === null ? null : { type: 'assign', deck, assign };
	}
	if (rest === 'tempo') {
		return typeof value === 'number' && value > 0 ? { type: 'tempo', deck, ratio: value } : null;
	}
	const v = unit(value);
	if (v === null) return null;
	if (rest === 'trim' || rest === 'filter' || rest === 'fader')
		return { type: rest, deck, value: v };
	const eq = /^eq\.(low|mid|high)$/.exec(rest);
	if (eq !== null && EQ.includes(eq[1] as EqBand)) {
		return { type: 'eq', deck, band: eq[1] as EqBand, value: v };
	}
	const stem = /^stem\.([a-z]+)\.gain$/.exec(rest);
	if (stem !== null && STEMS.includes(stem[1] as StemControl)) {
		return { type: 'stem_gain', deck, stem: stem[1] as StemControl, value: v };
	}
	return null;
}

/** Rest positions for a control the log never captured (a fresh channel strip). */
const NEUTRAL: Readonly<Record<string, number>> = {
	trim: TRACK_LOAD_RESET_NEUTRAL.trim,
	'eq.low': TRACK_LOAD_RESET_NEUTRAL.eq,
	'eq.mid': TRACK_LOAD_RESET_NEUTRAL.eq,
	'eq.high': TRACK_LOAD_RESET_NEUTRAL.eq,
	filter: TRACK_LOAD_RESET_NEUTRAL.filter
};
const STARTING_DECK_CONTROLS = ['trim', 'eq.low', 'eq.mid', 'eq.high', 'filter', 'fader'] as const;

function startingValue(
	doc: ReplayDoc,
	control: string,
	neutral: number | undefined
): ControlValue | undefined {
	if (control in doc.initial) return doc.initial[control];
	const first = doc.controls.find((ev) => ev.kind === 'set' && ev.control === control);
	return first !== undefined ? first.value : neutral;
}

/**
 * The mixer state every replayed deck starts from: the bundle's initial value, else the
 * control's first recorded value (it rested there until its first move), else the rest
 * position for a control the log never captured (settings made before REC, issue #17104).
 * A fader the log never captured is left alone: it has no neutral.
 */
export function startingCommands(doc: ReplayDoc, decks: readonly number[]): PerformanceCommand[] {
	const ids: [string, number | undefined][] = decks.flatMap((deck) =>
		STARTING_DECK_CONTROLS.map((c): [string, number | undefined] => [
			`deck.${deck}.${c}`,
			NEUTRAL[c]
		])
	);
	ids.push(['mixer.crossfader', 0.5]);
	const commands: PerformanceCommand[] = [];
	for (const [control, neutral] of ids) {
		const value = startingValue(doc, control, neutral);
		const command = value === undefined ? null : replayCommandFor(control, value);
		if (command !== null) commands.push(command);
	}
	return commands;
}

/** Set events in (from, to], in order; triggers are left to the deck reconcile. */
export function eventsBetween(doc: ReplayDoc, from: number, to: number): ReplayControlEvent[] {
	return doc.controls.filter((ev) => ev.kind === 'set' && ev.t > from && ev.t <= to);
}

/** What the real deck holds right now (a slice of PerformanceDeckSnapshot). */
export interface LiveDeck {
	stable_id: string | null;
	playing: boolean;
	position_ms: number;
}

/**
 * Load / play / seek commands that bring one real deck to the recorded deck view.
 * `requestedLoad` is the stable id this driver last asked the deck to load, so a
 * slow load is not re-dispatched every tick.
 */
export function planDeckCommands(
	deck: Deck,
	view: DeckView,
	live: LiveDeck,
	requestedLoad: string | null
): PerformanceCommand[] {
	const stableId = view.play?.stable_id ?? null;
	if (stableId === null) {
		return live.playing && !view.playing ? [{ type: 'play', deck, playing: false }] : [];
	}
	if (live.stable_id !== stableId) {
		if (requestedLoad === stableId) return [];
		return [{ type: 'load', deck, stable_id: stableId, replace_playing: true }];
	}
	const commands: PerformanceCommand[] = [];
	if (view.playing && view.positionMs !== null) {
		if (Math.abs(live.position_ms - view.positionMs) > REPLAY_DRIFT_RESEEK_MS) {
			commands.push({ type: 'seek', deck, position_ms: Math.max(0, Math.round(view.positionMs)) });
		}
		if (!live.playing) commands.push({ type: 'play', deck, playing: true });
	} else if (!view.playing && live.playing) {
		commands.push({ type: 'play', deck, playing: false });
	}
	return commands;
}
