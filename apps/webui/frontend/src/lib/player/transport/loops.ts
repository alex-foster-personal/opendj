/**
 * Loop endpoint math. Pure: takes a PQTZ beat grid and millisecond endpoints,
 * returns millisecond endpoints or throws. Extracted verbatim from
 * audio-engine.svelte.ts (T4 S2).
 *
 * An empty or collapsed loop is always an explicit error rather than a silent
 * clamp, because a zero-length loop is inaudible and would strand the deck with
 * no way for the DJ to tell why.
 *
 * The 5 loop and safety-loop class methods join this module at S10, once the
 * scheduler seam they mutate through has been extracted.
 */

import {
	quantizeToNearestBeat,
	positionWithinGridSpan,
	quantizeToNearestGridBeat,
	validateBeatGrid
} from '$lib/rb/beat-sync-math';
import type { AnlzBeat, AnlzCue, AnlzPhrase } from '$lib/rb/anlz-types';
import type { DeckId } from '$lib/rb/deck-slots';
import type { LoopMemory, LoopState, SafetyLoopSlot, QuantizeGrid } from '$lib/rb/deck-state-types';

type LoopSnapshot = LoopState;
type SafetyLoopSnapshot = SafetyLoopSlot;

/** Resolve the complete loop snapshot before scheduling. Manual loops snap
 * to the selected grid when available; PQTZ beat loops keep their already
 * resolved fractional endpoints. Both paths remain bounded by real duration. */
export function resolvedLoopState(
	loop: { in_ms: number; out_ms: number; bpm_estimate?: { bpm: number } },
	beatLength: number | null,
	durationMs: number,
	beats: readonly AnlzBeat[] | null,
	gridBeats: 1 | 4 | 8 | null
): LoopSnapshot {
	const snapped = beats !== null && gridBeats !== null && beatLength === null
		? quantizedLoopEndpointsMs(beats, loop, true, gridBeats)
		: quantizedLoopEndpointsMs([], loop, false);
	return {
		...loopEndpointsWithinDurationMs(snapped, durationMs),
		engaged: true,
		beat_length: beatLength,
		...(beatLength !== null && loop.bpm_estimate !== undefined ? { bpm_estimate: loop.bpm_estimate } : {})
	};
}

/** Keep a saved safety loop current only when it was captured from the exact
 * engaged loop being resized. A separately saved range remains intentional. */
export function replaceMatchingSafetyLoopSnapshot(
	safety: SafetyLoopSnapshot | null,
	previous: LoopSnapshot,
	next: LoopSnapshot
): SafetyLoopSnapshot | null {
	if (
		safety === null ||
		safety.in_ms !== previous.in_ms ||
		safety.out_ms !== previous.out_ms ||
		safety.beat_length !== previous.beat_length
	) {
		return safety;
	}
	return {
		in_ms: next.in_ms,
		out_ms: next.out_ms,
		beat_length: next.beat_length,
		...(next.bpm_estimate === undefined ? {} : { bpm_estimate: next.bpm_estimate }),
		armed: safety.armed
	};
}

/** Rebuild an armed safety slot as an exact PQTZ beat loop. The caller
 * decides which playback event triggers engagement; this helper only refuses
 * slots that cannot be reconstructed on-grid or that overrun duration. */
export function phaseLockedSafetyLoop(
	beats: readonly AnlzBeat[],
	safety: SafetyLoopSnapshot,
	durationMs: number
): LoopSnapshot | null {
	if (safety.beat_length === null) return null;
	if (!Number.isFinite(safety.beat_length) || safety.beat_length <= 0) return null;
	try {
		const range = exactBeatLoopRangeMs(beats, safety.in_ms, safety.beat_length, safety.in_ms);
		if (range.out_ms > durationMs) return null;
		return { ...range, engaged: true, beat_length: safety.beat_length };
	} catch {
		return null;
	}
}

/** The loop an armed safety slot engages when playback reaches its out.
 * A grid slot (beat_length set) is rebuilt phase-locked; a stored slot
 * (beat_length null, e.g. the track's active memory loop) or BPM-estimated
 * slot engages exactly as saved, without claiming measured-grid timing. */
export function safetyLoopToEngage(
	beats: readonly AnlzBeat[],
	safety: SafetyLoopSnapshot,
	durationMs: number
): LoopSnapshot | null {
	if (safety.beat_length !== null && safety.bpm_estimate === undefined) return phaseLockedSafetyLoop(beats, safety, durationMs);
	const { in_ms, out_ms } = safety;
	if (!Number.isFinite(in_ms) || !Number.isFinite(out_ms)) return null;
	if (in_ms < 0 || out_ms <= in_ms || out_ms > durationMs) return null;
	return { in_ms, out_ms, engaged: true, beat_length: safety.beat_length,
		...(safety.bpm_estimate === undefined ? {} : { bpm_estimate: safety.bpm_estimate }) };
}

/** rekordbox / CDJ ACTIVE LOOP (CUES-9967): the track's active memory loop
 * as an armed safety slot, or null when it has none (the caller then leaves
 * the deck's slot untouched). Hot-cue loops and malformed ranges never count. */
export function activeLoopSafetySlot(
	cues: readonly AnlzCue[] | null | undefined,
	durationMs: number
): SafetyLoopSnapshot | null {
	for (const cue of cues ?? []) {
		if (cue.kind !== 'loop' || cue.slot !== null || !cue.active_loop || cue.out_ms === null) continue;
		// A malformed saved cue (missing or non-finite endpoint) must never arm the slot.
		if (!Number.isFinite(cue.in_ms) || !Number.isFinite(cue.out_ms)) continue;
		if (cue.in_ms < 0 || cue.out_ms <= cue.in_ms || cue.out_ms > durationMs) continue;
		return { in_ms: cue.in_ms, out_ms: cue.out_ms, beat_length: null, armed: true };
	}
	return null;
}

/** True when linear playback on the current control segment has reached the
 * saved safety loop's exclusive out. Uses the control segment, not presented
 * position_ms, so a seek that starts past out does not count as reaching it. */
export function playbackReachedSafetyLoopOut(input: {
	active: boolean;
	startPositionSec: number;
	startContextTime: number;
	tempoRatio: number;
	atContextTime: number;
	safety: SafetyLoopSnapshot | null;
	liveLoop: LoopSnapshot | null;
}): boolean {
	const { safety, liveLoop } = input;
	if (!input.active) return false;
	if (safety === null || !safety.armed) return false;
	if (liveLoop !== null && liveLoop.engaged) return false;
	const outSec = safety.out_ms / 1000;
	if (!Number.isFinite(outSec) || input.startPositionSec >= outSec) return false;
	if (
		!Number.isFinite(input.startPositionSec) ||
		!Number.isFinite(input.startContextTime) ||
		!Number.isFinite(input.tempoRatio) ||
		!Number.isFinite(input.atContextTime)
	) {
		throw new RangeError('playbackReachedSafetyLoopOut requires finite segment times and tempo');
	}
	const elapsed = Math.max(0, input.atContextTime - input.startContextTime);
	const linear = input.startPositionSec + elapsed * input.tempoRatio;
	return linear >= outSec;
}

/** Explicit loop exit (click-out / MIDI loop exit) disarms SAFE without
 * clearing the saved endpoints, so the DJ can re-arm later. */
export function disarmSafetyLoopOnExplicitExit(
	safety: SafetyLoopSnapshot | null
): SafetyLoopSnapshot | null {
	if (safety === null || !safety.armed) return safety;
	return { ...safety, armed: false };
}

export function quantizedPositionMs(
	beats: readonly AnlzBeat[],
	positionMs: number,
	quantizeEnabled: boolean,
	/** The deck's selected quantize grid (pin a67bafbfc4b0); unused when quantizeEnabled is false - callers with nothing to snap to may pass 1. */
	gridBeats: 1 | 4 | 8 = 1
): number {
	if (!Number.isFinite(positionMs) || positionMs < 0) {
		throw new RangeError(`positionMs must be a finite non-negative number, got ${positionMs}`);
	}
	if (!quantizeEnabled) return positionMs;
	return quantizeToNearestGridBeat(beats, positionMs / 1000, gridBeats) * 1000;
}

export function quantizedLoopEndpointsMs(
	beats: readonly AnlzBeat[],
	loop: { in_ms: number; out_ms: number },
	quantizeEnabled: boolean,
	/** The deck's selected quantize grid (pin a67bafbfc4b0). Unused when
	 * quantizeEnabled is false - callers with nothing to snap to may pass 1. */
	gridBeats: 1 | 4 | 8 = 1
): { in_ms: number; out_ms: number } {
	if (
		!Number.isFinite(loop.in_ms) ||
		!Number.isFinite(loop.out_ms) ||
		loop.in_ms < 0 ||
		loop.out_ms <= loop.in_ms
	) {
		throw new RangeError(`loop requires finite 0 <= in_ms < out_ms, got ${loop.in_ms}..${loop.out_ms}`);
	}
	if (!quantizeEnabled) return { ...loop };
	const snapped = {
		in_ms: quantizeToNearestGridBeat(beats, loop.in_ms / 1000, gridBeats) * 1000,
		out_ms: quantizeToNearestGridBeat(beats, loop.out_ms / 1000, gridBeats) * 1000
	};
	if (snapped.out_ms <= snapped.in_ms) {
		throw new RangeError(
			`quantized loop collapsed at ${snapped.in_ms}ms; choose endpoints spanning distinct PQTZ beats`
		);
	}
	return snapped;
}

/** Bound a valid loop to the decoded audio duration. Overshoot is expected
 * for a final PQTZ interval that extends past the decoded buffer boundary;
 * an empty loop remains an explicit error. */
export function loopEndpointsWithinDurationMs(
	loop: { in_ms: number; out_ms: number },
	durationMs: number
): { in_ms: number; out_ms: number } {
	if (!Number.isFinite(durationMs) || durationMs <= 0) {
		throw new RangeError(`decoded duration must be finite and positive, got ${durationMs}`);
	}
	if (
		!Number.isFinite(loop.in_ms) ||
		!Number.isFinite(loop.out_ms) ||
		loop.in_ms < 0 ||
		loop.out_ms <= loop.in_ms
	) {
		throw new RangeError(`loop requires finite 0 <= in_ms < out_ms, got ${loop.in_ms}..${loop.out_ms}`);
	}
	const out_ms = Math.min(loop.out_ms, durationMs);
	if (out_ms <= loop.in_ms) {
		throw new RangeError(
			`loop would be empty at decoded duration ${durationMs}ms, got ${loop.in_ms}..${loop.out_ms}`
		);
	}
	return { in_ms: loop.in_ms, out_ms };
}

/**
 * Whether `beatCount` beats fit from the anchor AND the resulting loop ends
 * at or before the decoded audio duration, without throwing. A grid-only fit
 * check can still land past duration, at which point
 * `loopEndpointsWithinDurationMs` clips the engaged loop shorter than the
 * requested beat count; a render-path gate must use this instead, so a
 * choice is only enabled when engaging it will not silently clip. Mirrors
 * `beatJumpMovesTransportWithinDuration`'s try/catch predicate shape: a
 * render-path gate needs a boolean, not a thrown edge case, while the actual
 * engage command still fails loudly on a bad grid.
 */
export function beatLoopFitsWithinDuration(
	beats: readonly AnlzBeat[],
	positionMs: number,
	beatCount: number,
	durationMs: number,
	startMs?: number
): boolean {
	try {
		const range = exactBeatLoopRangeMs(beats, positionMs, beatCount, startMs);
		return range.out_ms <= durationMs;
	} catch {
		return false;
	}
}

/** Move an engaged, beat-aligned loop by whole real PQTZ beats without
 * changing its beat length. A boundary that cannot retain the whole loop is
 * refused rather than silently exiting or shortening the live loop.
 *
 * A manually-set loop endpoint is not required to sit exactly on a real PQTZ
 * beat (pin 334a50710ef0 defect B) - the DJ may have nudged it a few ms off
 * grid on purpose. The shift is computed on the nearest grid beat so the
 * whole-beat delta still makes sense, but each endpoint's own off-grid offset
 * from that nearest beat is carried forward unchanged rather than discarded,
 * so a manual loop never gets silently snapped to the grid by a beat jump. */
export function shiftLiveBeatLoopRangeMs(
	beats: readonly AnlzBeat[],
	loop: { in_ms: number; out_ms: number },
	deltaBeats: number,
	durationMs: number
): { in_ms: number; out_ms: number } {
	validateBeatGrid(beats);
	if (
		!Number.isFinite(loop.in_ms) ||
		!Number.isFinite(loop.out_ms) ||
		loop.in_ms < 0 ||
		loop.out_ms <= loop.in_ms
	) {
		throw new RangeError(`loop requires finite 0 <= in_ms < out_ms, got ${loop.in_ms}..${loop.out_ms}`);
	}
	if (!Number.isFinite(durationMs) || durationMs <= 0) {
		throw new RangeError(`decoded duration must be finite and positive, got ${durationMs}`);
	}
	if (!Number.isInteger(deltaBeats) || deltaBeats === 0) {
		throw new RangeError(`deltaBeats must be a non-zero integer, got ${deltaBeats}`);
	}
	const inSec = quantizeToNearestBeat(beats, loop.in_ms / 1000);
	const outSec = quantizeToNearestBeat(beats, loop.out_ms / 1000);
	const inIndex = beats.findIndex((beat) => beat.t === inSec);
	const outIndex = beats.findIndex((beat) => beat.t === outSec);
	const beatLength = outIndex - inIndex;
	const nextIn = inIndex + deltaBeats;
	const nextOut = nextIn + beatLength;
	if (inIndex < 0 || beatLength <= 0 || nextIn < 0 || nextOut >= beats.length) {
		throw new RangeError(`shifted live loop does not fit after ${deltaBeats} PQTZ beats`);
	}
	const inOffsetMs = loop.in_ms - inSec * 1000;
	const outOffsetMs = loop.out_ms - outSec * 1000;
	const nextInMs = beats[nextIn].t * 1000 + inOffsetMs;
	const nextOutMs = beats[nextOut].t * 1000 + outOffsetMs;
	// sol-review P1/P2 (334a50710ef0): the beat INDEX check above cannot see
	// a preserved manual offset - a negative inOffsetMs on an early beat can
	// push nextInMs below zero, and sufficiently different in/out offsets can
	// make the range empty or reversed, even though nextIn/nextOut are valid
	// indices. Refuse the whole shift rather than install it, matching this
	// function's existing policy above of refusing a boundary it cannot keep
	// whole instead of silently clamping or exiting.
	if (nextInMs < 0 || nextOutMs <= nextInMs) {
		throw new RangeError(
			`shifted live loop with preserved offsets ${nextInMs}..${nextOutMs}ms is empty, reversed, or negative`
		);
	}
	if (nextOutMs > durationMs) {
		throw new RangeError(`shifted live loop exceeds decoded duration ${durationMs}ms`);
	}
	return { in_ms: nextInMs, out_ms: nextOutMs };
}

/** An engaged loop's out point is exclusive and its in point is inclusive.
 * A beat jump that lands at or past out, or strictly before in, must be
 * pulled back inside, otherwise quantized seek exits the loop by contract.
 * All other targets retain their exact grid position.
 *
 * `beatJumpTargetMs` always returns a grid-EXACT time, but a preserved
 * manual loop endpoint can be off-grid (pin 334a50710ef0 defect B). An
 * exact-equality check against `loop.out_ms` can therefore never fire for
 * an off-grid out - defect A resurfacing for exactly the loops defect B
 * exists to preserve - so both boundaries are compared with < / >=
 * against the loop's real (possibly off-grid) ms values, not matched to a
 * specific beat index. */
export function targetWithinShiftedLiveLoopMs(
	beats: readonly AnlzBeat[],
	targetMs: number,
	loop: { in_ms: number; out_ms: number }
): number {
	validateBeatGrid(beats);
	if (!Number.isFinite(targetMs) || targetMs < 0) {
		throw new RangeError(`targetMs must be finite and non-negative, got ${targetMs}`);
	}
	if (targetMs >= loop.in_ms && targetMs < loop.out_ms) return targetMs;
	if (targetMs < loop.in_ms) {
		const followingBeat = beats.find((beat) => beat.t * 1000 >= loop.in_ms);
		const followingMs = followingBeat === undefined ? null : followingBeat.t * 1000;
		if (followingMs === null || followingMs >= loop.out_ms) {
			throw new RangeError(`shifted live loop in ${loop.in_ms}ms has no PQTZ beat before its exclusive out`);
		}
		return followingMs;
	}
	let precedingMs: number | null = null;
	for (const beat of beats) {
		if (beat.t * 1000 >= loop.out_ms) break;
		precedingMs = beat.t * 1000;
	}
	if (precedingMs === null || precedingMs < loop.in_ms) {
		throw new RangeError(`shifted live loop has no PQTZ beat before exclusive out ${loop.out_ms}ms`);
	}
	return precedingMs;
}

/** Whether a quantized seek target must exit an engaged loop. Exclusive out:
 * a target landing at or past the loop's out boundary always exits, matching
 * real Rekordbox behaviour for an ordinary manual seek that snaps outside a
 * loop. A beat-jump loop shift keeps this from firing by having its caller
 * skip the deck's coarser grid re-snap upstream (`quantizedSeek`'s
 * `skipGridQuantize`), so `targetMs` here is already the exact, loop-safe
 * beat and never arrives re-snapped onto that boundary (pin 334a50710ef0
 * defect A). */
export function loopExitOnSeekMs(
	targetMs: number,
	loop: { in_ms: number; out_ms: number; engaged: boolean } | null
): boolean {
	return loop !== null && loop.engaged && (targetMs < loop.in_ms || targetMs >= loop.out_ms);
}

/** `quantizedSeek`'s whole target-and-exit decision in one call, so the
 * production seek path and a direct test call are the same code (pin
 * 334a50710ef0 defect A). `beats` is null exactly when `quantizedSeek` has
 * nothing to snap to (quantize off or a gridless deck) - `ms` passes
 * through unchanged. `skipGridQuantize` is the beat-jump loop-shift escape:
 * true bypasses the deck's own coarser 1/4/8-beat re-snap entirely, so an
 * already loop-safe exact beat can never be pushed back onto the loop's
 * exclusive out boundary and disengage it underneath the jump. */
export function quantizedSeekDecisionMs(
	beats: readonly AnlzBeat[] | null,
	ms: number,
	gridBeats: 1 | 4 | 8,
	skipGridQuantize: boolean,
	loop: { in_ms: number; out_ms: number; engaged: boolean } | null
): { targetMs: number; exitLoop: boolean } {
	const targetMs =
		beats !== null && !skipGridQuantize ? quantizeToNearestGridBeat(beats, ms / 1000, gridBeats) * 1000 : ms;
	return { targetMs, exitLoop: loopExitOnSeekMs(targetMs, loop) };
}

/** The latest real PQTZ downbeat (bar 1, `n === 1`) at or before `positionMs`,
 * never the upcoming one. A fresh loop engaged with no explicit anchor should
 * feel forgiving about exact click timing: if the DJ's click landed slightly
 * late relative to the bar, quantizing forward to the NEXT downbeat would
 * silently skip a whole bar, which reads as far more wrong than starting a
 * beat or two behind where they meant to loop from. Matching the preceding
 * beat is the safer assumption. Only ever used for a fresh four-beat loop
 * with no explicit start_ms - every other loop length or an explicit anchor
 * keeps the existing nearest-beat behaviour. */
export function findPrecedingDownbeatMs(
	beats: readonly AnlzBeat[],
	positionMs: number
): number | null {
	validateBeatGrid(beats);
	if (!Number.isFinite(positionMs) || positionMs < 0) {
		throw new RangeError(`positionMs must be finite and non-negative, got ${positionMs}`);
	}
	const positionSec = positionMs / 1000;
	let candidate: AnlzBeat | null = null;
	for (const beat of beats) {
		if (beat.t > positionSec) break;
		if (beat.bar_phase_untrusted === true) continue;
		if (beat.n === 1) candidate = beat;
	}
	return candidate === null ? null : candidate.t * 1000;
}

export function precedingDownbeatMs(beats: readonly AnlzBeat[], positionMs: number): number {
	const anchor = findPrecedingDownbeatMs(beats, positionMs);
	if (anchor === null) {
		throw new RangeError(`no PQTZ downbeat (n===1) at or before ${positionMs}ms`);
	}
	return anchor;
}

/** Anchor for a fresh four-beat loop.
 *
 * Grid-level bar phase untrust (NATIVE-34) has no downbeat to trust, so this
 * returns undefined and the caller keeps the ordinary nearest-beat anchor.
 * Per-beat `bar_phase_untrusted` flags are skipped inside
 * `findPrecedingDownbeatMs` rather than disabling the whole grid.
 */
export function freshFourBeatAnchorMs(
	beats: readonly AnlzBeat[],
	positionMs: number,
	barPhaseUntrusted = false
): number | undefined {
	if (barPhaseUntrusted) return undefined;
	return findPrecedingDownbeatMs(beats, positionMs) ?? undefined;
}

/** Resize an engaged, beat-aligned loop to `beatCount` beats, anchored so
 * one side stays fixed (or both move together for `center`):
 *   - 'start': loop-in fixed, loop-out moves (current halve/double behaviour).
 *   - 'end': loop-out fixed, loop-in moves.
 *   - 'center': loop-out and loop-in move by equal, opposite PQTZ beat
 *     counts, like a Photoshop centered transform.
 * All three land on real PQTZ beat timestamps or throw - a centered resize
 * whose beat delta cannot be split evenly across both sides is refused
 * rather than guessed at, since sub-beat loops are not supported. */
export function resizedLoopRangeMs(
	beats: readonly AnlzBeat[],
	loop: { in_ms: number; out_ms: number },
	beatCount: number,
	anchor: 'start' | 'end' | 'center',
	durationMs: number
): { in_ms: number; out_ms: number } {
	validateBeatGrid(beats);
	if (!Number.isInteger(beatCount) || beatCount <= 0) {
		throw new RangeError(`beatCount must be a positive integer, got ${beatCount}`);
	}
	if (!Number.isFinite(durationMs) || durationMs <= 0) {
		throw new RangeError(`decoded duration must be finite and positive, got ${durationMs}`);
	}
	if (
		!Number.isFinite(loop.in_ms) ||
		!Number.isFinite(loop.out_ms) ||
		loop.in_ms < 0 ||
		loop.out_ms <= loop.in_ms
	) {
		throw new RangeError(`loop requires finite 0 <= in_ms < out_ms, got ${loop.in_ms}..${loop.out_ms}`);
	}
	const inSec = quantizeToNearestBeat(beats, loop.in_ms / 1000);
	const outSec = quantizeToNearestBeat(beats, loop.out_ms / 1000);
	const inIndex = beats.findIndex((beat) => beat.t === inSec);
	const outIndex = beats.findIndex((beat) => beat.t === outSec);
	if (inIndex < 0 || outIndex <= inIndex) {
		throw new RangeError(`loop ${loop.in_ms}..${loop.out_ms}ms does not align to real PQTZ beats`);
	}
	let newIn: number;
	let newOut: number;
	if (anchor === 'start') {
		newIn = inIndex;
		newOut = inIndex + beatCount;
	} else if (anchor === 'end') {
		newIn = outIndex - beatCount;
		newOut = outIndex;
	} else {
		const currentLength = outIndex - inIndex;
		const delta = beatCount - currentLength;
		if (delta % 2 !== 0) {
			throw new RangeError(
				`centered resize from ${currentLength} to ${beatCount} beats is not evenly splittable across both sides`
			);
		}
		const half = delta / 2;
		newIn = inIndex - half;
		newOut = outIndex + half;
	}
	if (newIn < 0 || newOut <= newIn || newOut >= beats.length) {
		throw new RangeError(
			`resized loop (${anchor}) to ${beatCount} beats does not fit on the grid from ${loop.in_ms}..${loop.out_ms}ms`
		);
	}
	if (beats[newOut].t * 1000 > durationMs) {
		throw new RangeError(`resized loop exceeds decoded duration ${durationMs}ms`);
	}
	return { in_ms: beats[newIn].t * 1000, out_ms: beats[newOut].t * 1000 };
}

export function exactBeatLoopRangeMs(
	beats: readonly AnlzBeat[],
	positionMs: number,
	beatCount: number,
	startMs?: number
): { in_ms: number; out_ms: number } {
	if (!Number.isFinite(beatCount) || beatCount <= 0) {
		throw new RangeError(`beatCount must be finite and positive, got ${beatCount}`);
	}
	const anchorMs = startMs ?? positionMs;
	if (!Number.isFinite(anchorMs) || anchorMs < 0) {
		throw new RangeError(`loop anchor must be a finite non-negative number, got ${anchorMs}`);
	}
	const startSec = quantizeToNearestBeat(beats, anchorMs / 1000);
	const startIndex = beats.findIndex((beat) => beat.t === startSec);
	const endIndex = startIndex + beatCount;
	if (startIndex < 0 || Math.ceil(endIndex) >= beats.length) {
		throw new RangeError(
			`${beatCount} PQTZ beats do not fit from loop anchor ${anchorMs}ms`
		);
	}
	// Fractions interpolate the measured adjacent PQTZ interval, never nominal
	// BPM. Whole-beat endpoints remain the exact recorded timestamps.
	const whole = Math.floor(endIndex);
	const fraction = endIndex - whole;
	const endSec = fraction === 0 ? beats[whole].t
		: beats[whole].t + fraction * (beats[whole + 1].t - beats[whole].t);
	return { in_ms: startSec * 1000, out_ms: endSec * 1000 };
}

/** Roll loop range (FXROLL, #9841). One beat or more: exactBeatLoopRangeMs's
 * nearest-beat start. Shorter: the nearer slot of `beatCount` beats measured
 * from the previous PQTZ beat (ties go to the earlier slot), with the slot width
 * taken from the measured interval that contains the start. */
export function rollLoopRangeMs(
	beats: readonly AnlzBeat[],
	anchorMs: number,
	beatCount: number
): { in_ms: number; out_ms: number } {
	if (beatCount >= 1) return exactBeatLoopRangeMs(beats, anchorMs, beatCount);
	validateBeatGrid(beats);
	const slotsPerBeat = 1 / beatCount;
	if (!Number.isInteger(slotsPerBeat) || (slotsPerBeat & (slotsPerBeat - 1)) !== 0) {
		throw new RangeError(`sub-beat roll length must be 1/2^n beats, got ${beatCount}`);
	}
	if (!Number.isFinite(anchorMs) || anchorMs < 0) {
		throw new RangeError(`loop anchor must be a finite non-negative number, got ${anchorMs}`);
	}
	const anchorSec = anchorMs / 1000;
	let k = -1;
	for (let i = 0; i < beats.length - 1; i++) if (beats[i].t <= anchorSec + 1e-9) k = i;
	if (k < 0 || anchorSec >= beats[beats.length - 1].t) {
		throw new RangeError(`no PQTZ beat interval contains loop anchor ${anchorMs}ms`);
	}
	const slotSec = beatCount * (beats[k + 1].t - beats[k].t);
	const exact = (anchorSec - beats[k].t) / slotSec;
	let j = Math.floor(exact);
	if (exact - j > 0.5 + 1e-9) j += 1;
	if (j >= slotsPerBeat) {
		if (k + 2 >= beats.length) {
			throw new RangeError(`${beatCount}-beat roll from ${anchorMs}ms does not fit on the grid`);
		}
		const nextSlot = beatCount * (beats[k + 2].t - beats[k + 1].t);
		return { in_ms: beats[k + 1].t * 1000, out_ms: (beats[k + 1].t + nextSlot) * 1000 };
	}
	const startSec = beats[k].t + j * slotSec;
	return { in_ms: startSec * 1000, out_ms: (startSec + slotSec) * 1000 };
}

/*
 * DECKCTL-6235c (alpha status I13): phrase quantize, the Q grid's 'phase'
 * option. With it selected, a quantized pause, seek or cue snaps to the
 * nearest phrase boundary from analysis (rekordbox PSSI, else own sections)
 * instead of to every 1, 4 or 8 beats. Each boundary is itself pulled onto
 * the nearest real beat, so a phrase snap always lands on the grid the deck
 * draws. Loops keep the 1-beat grid: a phrase is not a loop length.
 *
 * A track with no phrases falls back to the 4-beat (bar) snap, and says so
 * through `phraseQuantizeTip`, rather than snapping nowhere.
 */

/** The grid a loop uses: 'phase' loops on whole beats. */
export function loopGridBeats(grid: QuantizeGrid): 1 | 4 | 8 {
	return grid === 'phase' ? 1 : grid;
}

/** Phrase boundaries (every start plus the last end) as beat times in ms,
 * sorted and de-duplicated; empty when there is nothing to snap to. A
 * boundary outside the beat grid's span has no beat to land on, so it goes to
 * `offGridMs` rather than being clamped onto the grid's first or last beat. */
export function phraseBoundaries(
	beats: readonly AnlzBeat[],
	phrases: readonly AnlzPhrase[]
): { onGrid: number[]; offGridMs: number[] } {
	if (beats.length === 0 || phrases.length === 0) return { onGrid: [], offGridMs: [] };
	const raw: number[] = [];
	let lastEnd = -Infinity;
	for (const phrase of phrases) {
		if (Number.isFinite(phrase.start_s) && phrase.start_s >= 0) raw.push(phrase.start_s);
		if (Number.isFinite(phrase.end_s) && phrase.end_s > lastEnd) lastEnd = phrase.end_s;
	}
	if (Number.isFinite(lastEnd)) raw.push(lastEnd);
	const out = new Set<number>();
	const offGridMs: number[] = [];
	for (const sec of raw) {
		if (positionWithinGridSpan(beats, sec)) out.add(_nearestBeatSec(beats, sec) * 1000);
		else offGridMs.push(sec * 1000);
	}
	return { onGrid: [...out].sort((a, b) => a - b), offGridMs };
}

function _nearestBeatSec(beats: readonly AnlzBeat[], sec: number): number {
	let lo = 0;
	let hi = beats.length - 1;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if (beats[mid].t < sec) lo = mid + 1;
		else hi = mid;
	}
	const after = beats[lo];
	const before = lo > 0 ? beats[lo - 1] : after;
	return Math.abs(before.t - sec) <= Math.abs(after.t - sec) ? before.t : after.t;
}

function _nearest(sortedMs: readonly number[], ms: number): number {
	let best = sortedMs[0];
	for (const candidate of sortedMs) {
		if (Math.abs(candidate - ms) < Math.abs(best - ms)) best = candidate;
	}
	return best;
}

/** Where a quantized pause or cue lands on this grid choice. */
export function snappedPositionMs(
	beats: readonly AnlzBeat[],
	phrases: readonly AnlzPhrase[] | undefined,
	positionMs: number,
	grid: QuantizeGrid
): number {
	if (grid !== 'phase') return quantizedPositionMs(beats, positionMs, true, grid);
	// Like the 1/4/8 snap, a position beyond the grid's span stays put.
	if (!positionWithinGridSpan(beats, positionMs / 1000)) return positionMs;
	const { onGrid, offGridMs } = phraseBoundaries(beats, phrases ?? []);
	if (onGrid.length === 0 && offGridMs.length === 0) {
		return quantizedPositionMs(beats, positionMs, true, 4);
	}
	if (onGrid.length === 0) return positionMs;
	const target = _nearest(onGrid, positionMs);
	// The nearest phrase boundary lies off the grid: no beat to land on, and
	// snapping to a farther on-grid one would jump past it, so stay put.
	if (offGridMs.some((ms) => Math.abs(ms - positionMs) < Math.abs(target - positionMs))) {
		return positionMs;
	}
	return target;
}

/** `quantizedSeekDecisionMs` for the 'phase' choice; the 1/4/8 choices keep
 * calling that function unchanged. */
export function phraseSeekDecisionMs(
	beats: readonly AnlzBeat[] | null,
	phrases: readonly AnlzPhrase[] | undefined,
	ms: number,
	skipGridQuantize: boolean,
	loop: { in_ms: number; out_ms: number; engaged: boolean } | null
): { targetMs: number; exitLoop: boolean } {
	const targetMs =
		beats !== null && !skipGridQuantize ? snappedPositionMs(beats, phrases, ms, 'phase') : ms;
	return { targetMs, exitLoop: loopExitOnSeekMs(targetMs, loop) };
}

/** The hover title for the 'phase' option on this deck. */
export function phraseQuantizeTip(phrases: readonly AnlzPhrase[] | undefined): string {
	const count = phrases?.length ?? 0;
	return count === 0
		? 'Phrase snap - this track has no phrase analysis yet, so it snaps to the bar (4 beats) until it does'
		: `Phrase snap - seeks, cue and pause snap to the nearest boundary of this track's ${count} phrases; loops keep whole beats`;
}

/** The seek decision for any Q grid choice: 'phase' snaps to phrases, 1/4/8 as before. */
export function gridSeekDecisionMs(
	beats: readonly AnlzBeat[] | null,
	phrases: readonly AnlzPhrase[] | undefined,
	ms: number,
	grid: QuantizeGrid,
	skipGridQuantize: boolean,
	loop: { in_ms: number; out_ms: number; engaged: boolean } | null
): { targetMs: number; exitLoop: boolean } {
	return grid === 'phase'
		? phraseSeekDecisionMs(beats, phrases, ms, skipGridQuantize, loop)
		: quantizedSeekDecisionMs(beats, ms, grid, skipGridQuantize, loop);
}

/** Loop-in point for a LOOP IN press: the playhead, snapped to the deck's Q grid when `beats` is non-null (Q on). */
export function manualLoopInMs(
	beats: readonly AnlzBeat[] | null,
	positionMs: number,
	gridBeats: 1 | 4 | 8
): number {
	return quantizedPositionMs(beats ?? [], positionMs, beats !== null, gridBeats);
}

export type ManualLoopOutDecision =
	| { kind: 'engage'; loop: { in_ms: number; out_ms: number } }
	| { kind: 'refused'; reason: string };

export function manualLoopOutDecision(
	deck: DeckId,
	pendingInMs: number | null,
	playheadMs: number
): ManualLoopOutDecision {
	if (pendingInMs === null) {
		return {
			kind: 'refused',
			reason: `loop_out: no loop in point on deck ${deck} - press LOOP IN first`
		};
	}
	if (playheadMs <= pendingInMs) {
		return {
			kind: 'refused',
			reason:
				`loop_out: loop out must be after loop in (in ${Math.round(pendingInMs)} ms, ` +
				`playhead ${Math.round(playheadMs)} ms)`
		};
	}
	return { kind: 'engage', loop: { in_ms: pendingInMs, out_ms: playheadMs } };
}

export type ReloopDecision =
	| { kind: 'exit' }
	| { kind: 'reengage'; loop: LoopMemory }
	| { kind: 'refused'; reason: string };

export function reloopDecision(
	deck: DeckId,
	loop: LoopState | null,
	lastLoop: LoopMemory | null
): ReloopDecision {
	if (loop !== null && loop.engaged) return { kind: 'exit' };
	if (lastLoop !== null) return { kind: 'reengage', loop: lastLoop };
	return { kind: 'refused', reason: `reloop: no previous loop on deck ${deck} for this track` };
}

/** The loop RELOOP would bring back after `loop` is set: an engaged loop replaces it, anything else keeps `prev`. */
export function rememberedLoop(
	loop: LoopState | LoopSnapshot | null,
	prev: LoopMemory | null
): LoopMemory | null {
	if (loop === null || !loop.engaged) return prev;
	return { in_ms: loop.in_ms, out_ms: loop.out_ms, beat_length: loop.beat_length,
		...(loop.bpm_estimate === undefined ? {} : { bpm_estimate: loop.bpm_estimate }) };
}
