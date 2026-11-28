/**
 * BASSCLASH-17102: live bass clash detector and the optional non-master LOW duck.
 *
 * Pure functions over per-deck low-band level frames, so the detector and the
 * duck ramp are unit-tested without an AudioContext. The runtime
 * (bass-clash-runtime.svelte.ts) measures the frames from the deck graph and
 * applies the duck through the engine's own setEq.
 *
 * Every threshold is PROVISIONAL: it is the starting point for the blind A/B
 * calibration in the feature issue, and lives here in one config object.
 */

export type ClashDeckId = 1 | 2 | 3 | 4;

export interface BassClashConfig {
	/** Low-band (below LOWPASS_HZ) audible level, dBFS, a deck must reach to count as bass-active. */
	ON_FLOOR_DB: number;
	/** Hysteresis: once active, a deck stays active until it drops below this. */
	OFF_FLOOR_DB: number;
	/** A deck counts only while its low band sits within this many dB of its own running level (breakdowns drop out). */
	RELATIVE_DB: number;
	/** Running-level time constant (s) for that relative test. */
	RUNNING_TAU_S: number;
	/** Path gain (fader x crossfader x master ceiling) below which a deck is not audible on master. */
	AUDIBLE_MIN_GAIN: number;
	/** Two decks must both be bass-active this many beats before the warning shows. */
	ON_BEATS: number;
	/** The warning clears after this many beats with no clashing pair. */
	OFF_BEATS: number;
	/** Beat length when the master tempo is unknown. */
	FALLBACK_BPM: number;
	/** Lowpass corner of the measured band. */
	LOWPASS_HZ: number;
	/** LOW knob position (0..1, 0.5 flat) the non-master deck is ducked to; about -18 dB. */
	DUCK_TARGET_KNOB: number;
	/** Duck ramp: seconds to travel from the user's knob to the target. */
	DUCK_DOWN_S: number;
	/** Restore ramp: seconds to travel back. */
	DUCK_RESTORE_S: number;
	/** A LOW knob further than this from what the duck last wrote means the user moved it. */
	USER_MOVE_EPS: number;
}

export const BASS_CLASH_CONFIG: BassClashConfig = {
	ON_FLOOR_DB: -30,
	OFF_FLOOR_DB: -34,
	RELATIVE_DB: 6,
	RUNNING_TAU_S: 8,
	AUDIBLE_MIN_GAIN: 0.25,
	ON_BEATS: 4,
	OFF_BEATS: 2,
	FALLBACK_BPM: 120,
	LOWPASS_HZ: 150,
	DUCK_TARGET_KNOB: 0.15,
	DUCK_DOWN_S: 1,
	DUCK_RESTORE_S: 2,
	USER_MOVE_EPS: 0.005
};

export interface ClashDeckFrame {
	deck: ClashDeckId;
	playing: boolean;
	/** Pre-EQ low-band RMS, dBFS (-Infinity for silence). */
	lowDb: number;
	/** The LOW EQ the user set, in dB (the duck's own cut is excluded so it cannot clear the clash it answers). */
	userLowEqDb: number;
	/** Linear gain from the channel to master (fader, crossfader, routing). */
	busGain: number;
}

export interface ClashDeckState {
	runningDb: number;
	active: boolean;
}

export interface ClashState {
	clashing: boolean;
	/** Decks in the current clashing set (two or more), ascending. */
	decks: ClashDeckId[];
	/** ms the candidate condition has held (on) or been absent (off). */
	pendingMs: number;
	perDeck: Partial<Record<ClashDeckId, ClashDeckState>>;
}

export const initialClashState = (): ClashState => ({
	clashing: false,
	decks: [],
	pendingMs: 0,
	perDeck: {}
});

const _beatMs = (bpm: number | null, cfg: BassClashConfig): number =>
	60000 / (bpm !== null && bpm > 0 ? bpm : cfg.FALLBACK_BPM);

/** The level master actually carries from this deck's low band. */
export function audibleLowDb(frame: ClashDeckFrame): number {
	if (!frame.playing || frame.busGain <= 0) return -Infinity;
	return frame.lowDb + frame.userLowEqDb + 20 * Math.log10(frame.busGain);
}

function _stepDeck(
	prev: ClashDeckState | undefined,
	frame: ClashDeckFrame,
	dtMs: number,
	cfg: BassClashConfig
): ClashDeckState {
	const alpha = 1 - Math.exp(-dtMs / 1000 / cfg.RUNNING_TAU_S);
	const finite = Number.isFinite(frame.lowDb) && frame.playing;
	const runningDb =
		prev === undefined || !Number.isFinite(prev.runningDb)
			? finite
				? frame.lowDb
				: -Infinity
			: finite
				? prev.runningDb + alpha * (frame.lowDb - prev.runningDb)
				: prev.runningDb;
	const floor = prev?.active === true ? cfg.OFF_FLOOR_DB : cfg.ON_FLOOR_DB;
	const audible = frame.playing && frame.busGain >= cfg.AUDIBLE_MIN_GAIN;
	const nearOwnLevel = finite && frame.lowDb >= runningDb - cfg.RELATIVE_DB;
	return { runningDb, active: audible && nearOwnLevel && audibleLowDb(frame) >= floor };
}

/** Advance the detector by one frame of dtMs. Pure: returns a new state. */
export function stepClashDetector(
	prev: ClashState,
	frames: readonly ClashDeckFrame[],
	dtMs: number,
	masterBpm: number | null,
	cfg: BassClashConfig = BASS_CLASH_CONFIG
): ClashState {
	if (!(dtMs >= 0)) throw new RangeError(`stepClashDetector: dtMs must be >= 0, got ${dtMs}`);
	const perDeck: Partial<Record<ClashDeckId, ClashDeckState>> = {};
	for (const frame of frames)
		perDeck[frame.deck] = _stepDeck(prev.perDeck[frame.deck], frame, dtMs, cfg);
	const activeDecks = frames
		.map((f) => f.deck)
		.filter((d) => perDeck[d]?.active === true)
		.sort((a, b) => a - b);
	const candidate = activeDecks.length >= 2;
	const beatMs = _beatMs(masterBpm, cfg);
	if (prev.clashing === false) {
		const pendingMs = candidate ? prev.pendingMs + dtMs : 0;
		const on = pendingMs >= cfg.ON_BEATS * beatMs;
		return { clashing: on, decks: on ? activeDecks : [], pendingMs: on ? 0 : pendingMs, perDeck };
	} else if (prev.clashing === true) {
		if (candidate) return { clashing: true, decks: activeDecks, pendingMs: 0, perDeck };
		const pendingMs = prev.pendingMs + dtMs;
		const off = pendingMs >= cfg.OFF_BEATS * beatMs;
		return {
			clashing: !off,
			decks: off ? [] : prev.decks,
			pendingMs: off ? 0 : pendingMs,
			perDeck
		};
	}
	const _exhaustive: never = prev.clashing;
	throw new Error(`Unhandled clash state: ${String(_exhaustive)}`);
}

// ----- duck -----

export type DuckPhase = 'idle' | 'ducking' | 'restoring' | 'overridden';

export interface DuckDeckState {
	phase: DuckPhase;
	/** The user's LOW knob when the duck began; restored on clear. */
	userKnob: number;
	/** What the duck last wrote to the LOW knob. */
	written: number;
}

export interface DuckInput {
	enabled: boolean;
	/** This deck is in the clashing set and is not the master deck. */
	shouldDuck: boolean;
	/** The LOW knob as it is now (0..1). */
	knobNow: number;
	dtMs: number;
}

export interface DuckStep {
	state: DuckDeckState | null;
	/** Knob value to write, or null to leave the knob alone. */
	write: number | null;
}

const _toward = (from: number, to: number, maxStep: number): number =>
	Math.abs(to - from) <= maxStep ? to : from + Math.sign(to - from) * maxStep;

/**
 * One duck tick for one deck. `null` state is idle with nothing remembered.
 * A user move (knob differs from what the duck wrote) hands the knob back:
 * phase 'overridden' writes nothing until the clash clears for that deck.
 */
export function stepDuck(
	prev: DuckDeckState | null,
	input: DuckInput,
	cfg: BassClashConfig = BASS_CLASH_CONFIG
): DuckStep {
	if (
		prev !== null &&
		prev.phase !== 'overridden' &&
		Math.abs(input.knobNow - prev.written) > cfg.USER_MOVE_EPS
	) {
		return {
			state: input.shouldDuck ? { ...prev, phase: 'overridden', written: input.knobNow } : null,
			write: null
		};
	}
	const phase: DuckPhase = prev?.phase ?? 'idle';
	if (phase === 'overridden') {
		return { state: input.shouldDuck ? prev : null, write: null };
	} else if (phase === 'idle' || phase === 'ducking' || phase === 'restoring') {
		const wantDuck = input.enabled && input.shouldDuck;
		if (prev === null && !wantDuck) return { state: null, write: null };
		const userKnob = prev?.userKnob ?? input.knobNow;
		const from = prev?.written ?? input.knobNow;
		const target = wantDuck ? Math.min(userKnob, cfg.DUCK_TARGET_KNOB) : userKnob;
		const seconds = wantDuck ? cfg.DUCK_DOWN_S : cfg.DUCK_RESTORE_S;
		const span = Math.max(Math.abs(userKnob - cfg.DUCK_TARGET_KNOB), 1e-6);
		const next = _toward(from, target, (span * input.dtMs) / 1000 / seconds);
		if (!wantDuck && next === userKnob) return { state: null, write: next === from ? null : next };
		return {
			state: { phase: wantDuck ? 'ducking' : 'restoring', userKnob, written: next },
			write: next === from ? null : next
		};
	}
	const _exhaustive: never = phase;
	throw new Error(`Unhandled duck phase: ${String(_exhaustive)}`);
}

/** The LOW knob the user owns: the remembered one while the duck holds it. */
export const userLowKnob = (duck: DuckDeckState | null, knobNow: number): number =>
	duck !== null && duck.phase !== 'overridden' ? duck.userKnob : knobNow;
