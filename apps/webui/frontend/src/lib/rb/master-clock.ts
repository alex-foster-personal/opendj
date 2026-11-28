/**
 * DECKUX-16564: the ONE master clock. Every beat-indexed thing in the UI (the central click
 * track through the waveform rows, queued dial and fader moves, the agent's next-boundary
 * answer) counts beats, bars and phrases off the MASTER deck's beatgrid through this module,
 * so the lines a DJ sees and the moment a queued move lands always agree.
 *
 * - beat index: fractional index into the master's beatgrid (`gridBeatPosition`).
 * - bar: the grid's own downbeats (beat `n === 1`), so a grid that starts mid-bar keeps its bars.
 * - phrase: every `MASTER_PHRASE_BARS` bars (4, the same phrase the B2B LINK lane and its red
 *   lines use, LINK-108) from the anchor: the master's latest analysed phrase start at or before
 *   the playhead, else its first downbeat.
 *
 * Requirements (mini-PRD):
 *   ✔︎ ✅ 🎯 DECKUX-16564 the clock reads only the master's beatgrid.
 *     [if] there is no master deck [then] the clock is null with reason no_master
 *     [if] the master has no trusted beatgrid [then] the clock is null with reason no_beatgrid
 *     [if] the master sits past its last beat [then] reason off_grid; before its first beat it counts in to beat 0
 *   ✔︎ ✅ 🎯 DECKUX-16564 boundaries are whole master beat indices.
 *     [if] the master is at beat 5.5 [then] the next beat is 6, the next bar the next n==1 beat, the next phrase anchor + 16k
 *     [if] the master is exactly on a phrase start [then] the next phrase is the FOLLOWING one, never now
 *     [if] the analysed phrase starts 2 beats after a downbeat [then] the phrase lines sit on that phrase start
 *
 * Pure: no Svelte, no DOM, no allocation in `isPhraseStart`, `nextBoundaryIndex` or `beatsUntil`.
 */
import type { AnlzBeat, AnlzPhrase } from '$lib/rb/anlz-types';
import { beatTimeAt, gridBeatPosition } from '$lib/rb/beat-sync-math';
import { LINK_PHRASE_BARS } from '$lib/rb/link/link-phrase-lines';

export const MASTER_BEATS_PER_BAR = 4;
export const MASTER_PHRASE_BARS = LINK_PHRASE_BARS;
export const MASTER_PHRASE_BEATS = MASTER_BEATS_PER_BAR * MASTER_PHRASE_BARS;

export type MasterClockBoundary = 'beat' | 'bar' | 'phrase';
export type MasterClockUnavailable = 'no_master' | 'no_beatgrid' | 'off_grid';

/** The words for each reason, shown as the row tooltip and returned by the agent route. */
export const MASTER_CLOCK_UNAVAILABLE_TEXT: Readonly<Record<MasterClockUnavailable, string>> = {
	no_master: 'No click track: no deck is MASTER.',
	no_beatgrid: 'No click track: the MASTER deck has no trusted beatgrid yet.',
	off_grid: 'No click track: the MASTER playhead is outside its beatgrid.'
};

export interface MasterClock {
	beats: readonly AnlzBeat[];
	/** Fractional master beat index at the sampled position. */
	beatIndex: number;
	/** Master beat index where a phrase starts; phrases repeat every MASTER_PHRASE_BEATS. */
	anchorIndex: number;
}

export type MasterClockResult =
	{ ok: true; clock: MasterClock } | { ok: false; reason: MasterClockUnavailable };

function _mod(x: number, period: number): number {
	return x - period * Math.floor(x / period);
}

/** Beat index of the latest analysed (non-ambient) phrase start at or before `positionSec`. */
function _analysedPhraseStart(
	beats: readonly AnlzBeat[],
	phrases: readonly AnlzPhrase[],
	positionSec: number
): number | null {
	let startS: number | null = null;
	for (const phrase of phrases) {
		if (phrase.ambient === true || phrase.start_s > positionSec) continue;
		if (startS === null || phrase.start_s > startS) startS = phrase.start_s;
	}
	if (startS === null) return null;
	const index = gridBeatPosition(beats, startS);
	return index === null ? null : Math.round(index);
}

/** Fractional beat index at `positionSec`; before the first beat it extrapolates at the first
 * beat's spacing (a cued track sits in its intro and the click track still shows), past the
 * last beat it is null. */
function _beatIndexAt(beats: readonly AnlzBeat[], positionSec: number): number | null {
	if (!Number.isFinite(positionSec)) return null;
	const span = beats[1].t - beats[0].t;
	if (positionSec < beats[0].t) return span > 0 ? (positionSec - beats[0].t) / span : null;
	return gridBeatPosition(beats, positionSec);
}

/** The clock at the master's `positionSec`. `beats` null means the master has no trusted grid;
 * `hasMaster` false means no deck is master. */
export function masterClockFrom(input: {
	hasMaster: boolean;
	beats: readonly AnlzBeat[] | null;
	positionSec: number;
	phrases: readonly AnlzPhrase[];
}): MasterClockResult {
	if (!input.hasMaster) return { ok: false, reason: 'no_master' };
	if (input.beats === null || input.beats.length < 2) return { ok: false, reason: 'no_beatgrid' };
	const beatIndex = _beatIndexAt(input.beats, input.positionSec);
	if (beatIndex === null) return { ok: false, reason: 'off_grid' };
	const analysed = _analysedPhraseStart(input.beats, input.phrases, input.positionSec);
	const firstDownbeat = input.beats.findIndex((beat) => beat.n === 1);
	const anchorIndex = analysed ?? (firstDownbeat < 0 ? 0 : firstDownbeat);
	return { ok: true, clock: { beats: input.beats, beatIndex, anchorIndex } };
}

/** True when whole master beat `index` starts a phrase. */
export function isPhraseStart(clock: MasterClock, index: number): boolean {
	return _mod(index - clock.anchorIndex, MASTER_PHRASE_BEATS) === 0;
}

/** True when whole master beat `index` is a downbeat on the master's grid. */
export function isBarStart(clock: MasterClock, index: number): boolean {
	return clock.beats[index]?.n === 1;
}

/** The first whole master beat index strictly after the clock's position that starts a
 * `boundary`, or null when the grid ends first. */
export function nextBoundaryIndex(
	clock: MasterClock,
	boundary: MasterClockBoundary
): number | null {
	const next = Math.max(0, Math.floor(clock.beatIndex) + 1);
	const last = clock.beats.length - 1;
	if (boundary === 'beat') return next <= last ? next : null;
	if (boundary === 'phrase') {
		const index =
			clock.anchorIndex +
			Math.ceil((next - clock.anchorIndex) / MASTER_PHRASE_BEATS) * MASTER_PHRASE_BEATS;
		return index <= last ? index : null;
	}
	for (let index = next; index <= last; index += 1) if (clock.beats[index].n === 1) return index;
	return null;
}

/** Beats from the clock's position to master beat `index` (negative once it has passed). */
export function beatsUntil(clock: MasterClock, index: number): number {
	return index - clock.beatIndex;
}

/** Master track time (seconds) of whole or fractional master beat `index`. */
export function masterBeatTimeSec(clock: MasterClock, index: number): number {
	return beatTimeAt(clock.beats, index);
}
