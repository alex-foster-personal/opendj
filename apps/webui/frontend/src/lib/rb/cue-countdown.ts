/**
 * Bars and beats from the playhead to the next cue ahead (#9977), as rekordbox
 * and the CDJ-3000 show it. Pure: counted on the measured grid, never on a
 * nominal BPM, so a drifting grid still counts the beats the operator hears.
 */

import type { AnlzBeat, AnlzCue } from './anlz-types';
import { beatCoordinate } from './rescue-beat-stamp';

const BEATS_PER_BAR = 4;

/** Cues the countdown aims at: memory cues, hot cues and loop starts. The
 * `transition_in` marker is the automix's, not a cue the operator set. */
const COUNTED_KINDS: ReadonlySet<AnlzCue['kind']> = new Set(['memory', 'hot_cue', 'loop']);

export interface CueCountdown {
	bars: number;
	beats: number;
	cue: AnlzCue;
}

/** Whole bars and beats to the nearest counted cue strictly ahead of
 * `positionMs`; null when none is ahead or the grid cannot place either end. */
export function nextCueCountdown(
	cues: readonly AnlzCue[],
	beats: readonly Pick<AnlzBeat, 't'>[],
	positionMs: number
): CueCountdown | null {
	if (beats.length < 2 || !Number.isFinite(positionMs)) return null;
	const here = beatCoordinate(beats, positionMs / 1000);
	if (here === null) return null;
	let next: AnlzCue | null = null;
	for (const cue of cues) {
		if (!COUNTED_KINDS.has(cue.kind) || !Number.isFinite(cue.in_ms) || cue.in_ms <= positionMs)
			continue;
		if (next === null || cue.in_ms < next.in_ms) next = cue;
	}
	if (next === null) return null;
	const there = beatCoordinate(beats, next.in_ms / 1000);
	if (there === null) return null;
	const ahead = Math.floor(there - here);
	return { bars: Math.floor(ahead / BEATS_PER_BAR), beats: ahead % BEATS_PER_BAR, cue: next };
}

/** `bars.beats`, or an empty string when there is nothing to count down to. */
export function formatCueCountdown(result: CueCountdown | null): string {
	return result === null ? '' : `${result.bars}.${result.beats}`;
}
