/**
 * CUEOUT-14: constants, types and pure helpers for cue/master alignment.
 *
 * No runes. The stateful controller stays in cue-align.svelte.ts, which
 * re-exports every name from this module so existing importers stay unchanged.
 */

import type { DeckId, HeadphoneAlignmentMode } from '$lib/player/constants';
import {
	CUE_LATENCY_PEAK_MIN,
	CUE_LATENCY_PEAK_TARGET,
	type CalibrationProbeKind
} from '$lib/player/cue-latency';
import { CUE_ALIGN_RUNS } from '$lib/player/cue-align-policy';
import type { CueCalibrationRecord } from '$lib/player/mixer-config';
import type { CueCalibrationFailure } from '$lib/rb/mixer-types';

/** Max-minus-min across the three runs of ONE bus, above which nothing is applied. */
export const CUE_ALIGN_MAX_SPREAD_MS = 10;
/** Post-apply verification accepts when |cue minus master| is at most this. Same order of
 * magnitude as `CUE_ALIGN_MAX_SPREAD_MS`: confirms alignment within measurement noise. */
export const CUE_ALIGN_VERIFY_TOLERANCE_MS = 10;
/** Below this the capture is room noise correlating with itself, i.e. the bus
 * was never heard at all rather than heard faintly. Measured: a dead acoustic
 * path scores 0.00-0.03, a faint but real one 0.09 upward. */
export const SILENT_PEAK_MAX = 0.05;

export type CueAlignBus = 'master' | 'cue';

/** Whether a chirp measures raw path latency or confirms applied delays. */
export type CueAlignChirpPurpose = 'measure' | 'verify';

/** One rung of the stage-one ramp: the gain tried, what the mic scored, and
 * the lag that attempt measured. */
export interface LevelAttempt {
	gain: number;
	peak: number;
	lagMs: number;
}

/**
 * Stage one's stop rule, as a pure function over what the ramp has heard.
 *
 * Prefers the first rung comfortably above the refusal line, falls back to the
 * best rung that cleared it at all, and returns null when none did. Taking the
 * best rather than the first of the marginal ones matters because the ladder is
 * not monotonic in practice: a bus can score worse at full level than at half,
 * when the extra drive buys distortion rather than signal.
 */
export function chooseLevelRung(
	attempts: readonly LevelAttempt[]
): { gain: number; lagMs: number } | null {
	const clearing = attempts.filter((attempt) => attempt.peak >= CUE_LATENCY_PEAK_MIN);
	if (clearing.length === 0) return null;
	const comfortable = clearing.find((attempt) => attempt.peak >= CUE_LATENCY_PEAK_TARGET);
	const chosen =
		comfortable ?? clearing.reduce((best, next) => (next.peak > best.peak ? next : best));
	return { gain: chosen.gain, lagMs: chosen.lagMs };
}

/** What a run writes when it succeeds. `persist` performs all three writes. */
export interface AppliedAlignment {
	head_delay_ms: number;
	master_delay_ms: number;
	record: CueCalibrationRecord;
}

export interface MicHandle {
	stop(): void;
}

/** A capture that is already running. `startedAtSec` is the shared-clock time
 * of its FIRST frame, which is what turns a captured position into a latency. */
export interface OpenCapture {
	startedAtSec: number;
	samples: Promise<Float32Array>;
}

export interface CueAlignEffects {
	sampleRate(): number;
	getUserMedia(): Promise<MicHandle>;
	/** Schedule the chirp to BEGIN at `whenSec` on the shared clock. */
	playTrain(
		bus: CueAlignBus,
		reference: Float32Array,
		sampleRate: number,
		signal: AbortSignal,
		gain: number,
		whenSec: number,
		purpose?: CueAlignChirpPurpose
	): Promise<void>;
	/** Open the capture and resolve only once it is really running. */
	openCapture(
		mic: MicHandle,
		durationMs: number,
		sampleRate: number,
		signal: AbortSignal
	): Promise<OpenCapture>;
	/** The shared clock the capture and the chirp are both measured against. */
	contextTimeSec(): number;
	sleep(ms: number): Promise<void>;
	/** Pause every playing deck and say which, so resume touches only those. */
	pauseDecks(): Promise<DeckId[]>;
	resumeDecks(decks: readonly DeckId[]): Promise<void>;
	/** Epoch milliseconds, for `measured_at`. */
	now(): number;
	persist(result: AppliedAlignment): void;
	readDelays(): { head_delay_ms: number; master_delay_ms: number };
	setDelays(delays: { head_delay_ms: number; master_delay_ms: number }): void;
	alignmentMode(): HeadphoneAlignmentMode;
	deviceIds(): { cue: string; master: string | null };
	/** Which calibration stimulus this run plays, from persisted mixer config. */
	calibrationProbe(): CalibrationProbeKind;
	/** Observer, not a decision input: stage one reports each rung it tries and
	 * the peak it got, so the operator can move the ear cup and watch the number
	 * climb instead of waiting for a verdict. Nothing branches on it. */
	onProbe?(probe: CueAlignProbe): void;
}

/** One stage-one attempt. `peak` is null while that rung is still playing. */
export interface CueAlignProbe {
	bus: CueAlignBus;
	gain: number;
	peak: number | null;
	/** What this attempt measured, null while it is still playing. Two attempts
	 * at one rung that agree on peak but not on lag are a clock problem, not an
	 * acoustic one, which is the distinction this field exists to expose. */
	lagMs: number | null;
	best: number;
	threshold: number;
}

export function median3(values: readonly number[]): number {
	if (values.length !== CUE_ALIGN_RUNS) {
		throw new RangeError(`median expects ${CUE_ALIGN_RUNS} runs, got ${values.length}`);
	}
	return [...values].sort((left, right) => left - right)[1];
}

export function spreadMs(values: readonly number[]): number {
	return Math.max(...values) - Math.min(...values);
}

export class _Aborted extends Error {
	constructor() {
		super('cue alignment calibration aborted');
		this.name = 'CueAlignAborted';
	}
}

/**
 * A bus the mic never heard, at any rung of the gain ladder. Carries the best
 * peak of the whole ramp, and separates the two failures that look identical
 * on screen but have nothing in common:
 *
 * - a peak near zero means NOTHING acoustic arrived. Raising the level cannot
 *   fix that. It is a routing fault (the bus points at a device nobody is
 *   listening to) or an input that returns digital silence.
 * - a peak that climbed but stalled short is genuinely too quiet, and the
 *   remaining lever is the OS output volume, which a page cannot set.
 */
export class _MicCouldNotHear extends Error {
	readonly failure: CueCalibrationFailure;
	constructor(bus: CueAlignBus, peak: number) {
		const what = bus === 'master' ? 'speakers' : 'headphones';
		const routing =
			bus === 'master'
				? 'the room output really is the speakers and not a headphone jack'
				: 'the headphones really are plugged into the selected cue output';
		const fix =
			peak < SILENT_PEAK_MAX
				? `Nothing at all reached the microphone, so this is not a volume problem. Check that ${routing}, and that the selected input is a live microphone.`
				: bus === 'master'
					? 'Turn the macOS output volume up, or move the laptop closer to the speakers.'
					: 'Hold one ear cup right against the laptop microphone, and turn that output device up in macOS Sound settings: a web page cannot set a device volume itself.';
		super(
			`The mic could not hear the ${what} even at full chirp level ` +
				`(best peak ${peak.toFixed(2)}, needs ${CUE_LATENCY_PEAK_MIN}). ${fix}`
		);
		this.name = 'CueAlignMicCouldNotHear';
		this.failure = peak < SILENT_PEAK_MAX ? 'no_input_signal' : 'weak_correlation';
	}
}

export interface CueAlignController {
	/** Resolves when the run reaches applied, failed or was aborted. Rejects only when a run is already in flight. */
	run(opts: { interactive: boolean }): Promise<void>;
	/** The operator has the ear cup on the mic (interactive runs only). */
	continueCueCheck(): void;
	abort(): void;
	running(): boolean;
}
