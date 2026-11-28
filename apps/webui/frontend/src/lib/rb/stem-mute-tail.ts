/**
 * Stem mute echo tail (issue #10325, djay Mute FX and Serato stem echo,
 * behaviour mimicked): a stem mute opens the stem's FX send now and closes it
 * a beat fraction later, so the channel ECHO rings out instead of a hard cut.
 * Pure scheduling only; the engine hook applies the steps through
 * `setStemFxSend`.
 *
 * Requirements (mini-PRD):
 *   ? stemMuteTail: open now, close tailBeats * 60 / bpm later; a 0 tail is no tail.
 *     [if] a bad bpm falls back to a default tempo [then ⛔️]
 *   ? tailsForSolo: one schedule per stem the solo silences, none for the soloed stem.
 *   ? cancelTail: an unmute inside the tail closes the send at that instant.
 */

import type { StemControl } from './stem-types';

export const STEM_MUTE_TAIL_BEATS = [0, 0.5, 0.75, 1] as const;
export type StemMuteTailBeats = (typeof STEM_MUTE_TAIL_BEATS)[number];

export interface StemMuteTailSchedule {
	/** Context time the FX send opens. */
	openAt: number;
	/** Context time the FX send closes. */
	closeAt: number;
}

export interface StemSoloTail extends StemMuteTailSchedule {
	stem: StemControl;
}

function _assertBpm(bpm: number): void {
	if (!Number.isFinite(bpm) || bpm <= 0) {
		throw new RangeError(`stem mute tail bpm must be finite and positive, got ${String(bpm)}`);
	}
}

function _assertTailBeats(tailBeats: number): asserts tailBeats is StemMuteTailBeats {
	if (!(STEM_MUTE_TAIL_BEATS as readonly number[]).includes(tailBeats)) {
		throw new RangeError(
			`stem mute tail beats must be one of ${STEM_MUTE_TAIL_BEATS.join(', ')}, got ${String(tailBeats)}`
		);
	}
}

/** The send schedule for one muted stem, or null when the tail is 0 (a hard cut). */
export function stemMuteTail(
	bpm: number,
	tailBeats: number,
	now: number
): StemMuteTailSchedule | null {
	_assertBpm(bpm);
	_assertTailBeats(tailBeats);
	if (!Number.isFinite(now))
		throw new RangeError(`stem mute tail now must be finite, got ${String(now)}`);
	if (tailBeats === 0) return null;
	return { openAt: now, closeAt: now + (tailBeats * 60) / bpm };
}

/** One tail per stem an exclusive solo of `soloed` silences; none for `soloed` itself. */
export function tailsForSolo(
	stems: readonly StemControl[],
	soloed: StemControl,
	bpm: number,
	tailBeats: number,
	now: number
): StemSoloTail[] {
	const out: StemSoloTail[] = [];
	for (const stem of stems) {
		if (stem === soloed) continue;
		const schedule = stemMuteTail(bpm, tailBeats, now);
		if (schedule !== null) out.push({ stem, ...schedule });
	}
	return out;
}

/** An unmute while the tail rings closes the send now; null once the tail has already closed. */
export function cancelTail(
	schedule: StemMuteTailSchedule,
	now: number
): { closeAt: number } | null {
	if (now >= schedule.closeAt) return null;
	return { closeAt: Math.max(now, schedule.openAt) };
}
