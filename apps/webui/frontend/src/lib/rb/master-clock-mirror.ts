/**
 * The agent's view of the one master clock (master-clock.ts): the `master_clock` block of the
 * UI mirror, which `GET /api/v1/master-clock` and the MCP `master_clock` tool answer. It names
 * the next master beat, bar and phrase boundary in beats and in wall milliseconds from the
 * sample, so an agent can time a queued move on the same grid the click track draws.
 *
 * Requirements (mini-PRD):
 *   ✔︎ ✅ 🎯 The block says where the next beat, bar and phrase start fall.
 *     [if] the master plays at 128 BPM, pitch 1, at beat 5.5 [then] next beat index 6 is 0.5 beats and 234.4 ms away
 *     [if] the master runs at pitch 1.05 [then] the wall ms shrink by 1.05, the beats do not
 *     [if] there is no master or no trusted grid [then] available is false with the reason and its words
 *
 * Pure: no Svelte, no DOM.
 */
import type { AnlzBeat } from '$lib/rb/anlz-types';
import {
	MASTER_BEATS_PER_BAR,
	MASTER_CLOCK_UNAVAILABLE_TEXT,
	MASTER_PHRASE_BEATS,
	type MasterClock,
	type MasterClockBoundary,
	type MasterClockResult,
	masterBeatTimeSec,
	nextBoundaryIndex
} from '$lib/rb/master-clock';

export interface MasterClockBoundaryMirror {
	/** Master beatgrid index of the boundary. */
	index: number;
	/** Beats from the sample to it. */
	in_beats: number;
	/** Wall milliseconds from the sample to it at the master's current pitch. */
	in_ms: number;
	/** Master track time of the boundary. */
	master_time_ms: number;
}

export interface MasterClockMirror {
	available: boolean;
	reason: string | null;
	reason_text: string | null;
	master_deck: number | null;
	bpm: number | null;
	beat_index: number | null;
	/** 1..4 on the master's grid, the beat the master is in. */
	beat_in_bar: number | null;
	/** 1..16, the beat of the phrase the master is in. */
	beat_in_phrase: number | null;
	beats_per_bar: number;
	phrase_beats: number;
	next_beat: MasterClockBoundaryMirror | null;
	next_bar: MasterClockBoundaryMirror | null;
	next_phrase: MasterClockBoundaryMirror | null;
}

function _boundary(
	clock: MasterClock,
	boundary: MasterClockBoundary,
	positionSec: number,
	pitch: number
): MasterClockBoundaryMirror | null {
	const index = nextBoundaryIndex(clock, boundary);
	if (index === null) return null;
	const timeSec = masterBeatTimeSec(clock, index);
	return {
		index,
		in_beats: Math.round((index - clock.beatIndex) * 1000) / 1000,
		in_ms: Math.round(((timeSec - positionSec) / pitch) * 1000 * 10) / 10,
		master_time_ms: Math.round(timeSec * 1000 * 10) / 10
	};
}

function _bpmAt(beats: readonly AnlzBeat[], index: number): number | null {
	const beat = beats[Math.max(0, Math.min(beats.length - 1, Math.floor(index)))];
	return beat === undefined ? null : beat.bpm;
}

/** The mirror block for `result` (master-clock.ts) sampled at the master's position and pitch. */
export function masterClockMirror(input: {
	masterDeck: number | null;
	result: MasterClockResult;
	positionMs: number;
	pitch: number;
}): MasterClockMirror {
	const base = {
		master_deck: input.masterDeck,
		beats_per_bar: MASTER_BEATS_PER_BAR,
		phrase_beats: MASTER_PHRASE_BEATS
	};
	if (!input.result.ok)
		return {
			...base,
			available: false,
			reason: input.result.reason,
			reason_text: MASTER_CLOCK_UNAVAILABLE_TEXT[input.result.reason],
			bpm: null,
			beat_index: null,
			beat_in_bar: null,
			beat_in_phrase: null,
			next_beat: null,
			next_bar: null,
			next_phrase: null
		};
	const clock = input.result.clock;
	const pitch = input.pitch > 0 ? input.pitch : 1;
	const positionSec = input.positionMs / 1000;
	const whole = Math.floor(clock.beatIndex);
	const bpm = _bpmAt(clock.beats, clock.beatIndex);
	const intoPhrase =
		(((whole - clock.anchorIndex) % MASTER_PHRASE_BEATS) + MASTER_PHRASE_BEATS) %
		MASTER_PHRASE_BEATS;
	return {
		...base,
		available: true,
		reason: null,
		reason_text: null,
		bpm: bpm === null ? null : Math.round(bpm * pitch * 100) / 100,
		beat_index: Math.round(clock.beatIndex * 1000) / 1000,
		beat_in_bar: whole >= 0 ? (clock.beats[whole]?.n ?? null) : null,
		beat_in_phrase: intoPhrase + 1,
		next_beat: _boundary(clock, 'beat', positionSec, pitch),
		next_bar: _boundary(clock, 'bar', positionSec, pitch),
		next_phrase: _boundary(clock, 'phrase', positionSec, pitch)
	};
}
