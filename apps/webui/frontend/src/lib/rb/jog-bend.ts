/**
 * Jog-style temporary pitch bend: the pure half (NUDGE-01..NUDGE-03,
 * private-path-redacted).
 *
 * A bend is a temporary rate offset on a PLAYING deck, proportional to how
 * fast the DJ moves a jog ring, drags the waveform or swipes the trackpad,
 * that springs back to the deck's base rate shortly after the input stops.
 * It never seeks: the position only ever moves by playing faster or slower.
 *
 * Model: one first-order state per deck, `level` (a rate fraction, 0.03 =
 * 3% faster), evolving toward `drive` with time constant `tauMs`:
 *
 *   dL/dt = (drive - L) / tau
 *
 * - An input of `deltaMs` (the phase displacement the DJ asked for, positive =
 *   ahead) is an impulse: L += deltaMs / tau. The impulse response integrates
 *   to exactly `deltaMs`, so N jog ticks displace the deck by N x msPerTick
 *   whatever the tick rate, and a fast flick is a large short bend while a
 *   slow turn is a small long one. This is Mixxx's jog filter (a moving
 *   average, `Rotary(25)` in ratecontrol.cpp) restated in continuous time so
 *   it does not depend on the audio buffer size (Mixxx's own FIXME there).
 * - A held key sets `drive` (Mixxx `rate_temp_up/down`, default 2% fine, 4%
 *   coarse); release sets it back to 0 and the level decays the same way.
 * - The level saturates at +-maxBend (anti-windup), so the worst-case settle
 *   time is bounded: tau x ln(maxBend / settleEpsilon) = 91 ms.
 * - The output `bend` is the level clamped to +-maxBend, and snapped to
 *   EXACTLY 0 once it is under `settleEpsilon` with no drive, so the deck
 *   returns to its base rate exactly (a lock that compares tempos for
 *   equality must see the base again, never base x 1.0000001).
 *
 * Everything is closed-form in time, so the state can be evaluated at any
 * instant (an input event, an animation frame, an audio-thread block) without
 * stepping, and nothing here allocates after `createJogBendState`.
 *
 * Requirements:
 *   ✔︎ ✅ 🎯 NUDGE-01 a bend decays to exactly the base rate within 100 ms of the last input.
 *     [if] one coarse impulse then 100 ms of silence [then] bend is exactly 0
 *     [if] a 4% hold is released [then] bend is exactly 0 within 100 ms
 *     [if] bend is evaluated 1 ms after an impulse [then] it is still non-zero (it does decay, not cut)
 *   ✔︎ ✅ 🎯 NUDGE-02 a bend is proportional to input velocity and clamped.
 *     [if] ticks arrive twice as fast [then] the steady bend doubles
 *     [if] a huge flick arrives [then] |bend| never exceeds maxBend
 *     [if] input is negative [then] bend is negative (slower)
 *   ✔︎ ✅ 🎯 NUDGE-03 displacement equals what was asked, when unclamped.
 *     [if] N impulses of d ms settle [then] integral of bend is N x d ms (1e-6)
 *     [if] the integral is taken piecewise over arbitrary splits [then] it equals the whole
 *     [if] the bend saturates [then] pushDisplacement returns LESS than asked (reported, not hidden)
 */

/** Every tunable in one place. Proposed values, to calibrate against the maintainer's hands. */
export const JOG_BEND = {
	/** Time constant of the spring back to base (ms). With the level saturated at maxBend the
	 * worst-case settle is tau x ln(maxBend / settleEpsilon) = 18 x ln(160) = 91 ms. */
	tauMs: 18,
	/** |bend| under this with no drive snaps to exactly 0 (0.05% of rate: inaudible, 0.5 ms/s). */
	settleEpsilon: 0.0005,
	/** Largest temporary rate offset (8%). Mixxx does not clamp; a phase vocoder past ~10% smears. */
	maxBend: 0.08,
	/** Displacement per jog tick (ms), Mixxx's playing-jog formula integrated: one tick adds
	 * bendScale (0.8, Pioneer-DDJ-FLX4-script.js) x jogSensitivity (0.1, ratecontrol.cpp) to the
	 * rate for one engine callback (512 frames at 44.1 kHz) = 0.8 x 0.1 x 512 / 44100 s. */
	jogMsPerTick: (0.8 * 0.1 * 512 * 1000) / 44100,
	/** Drag on the waveform: ONE PIXEL IS ONE JOG TICK (Mixxx's formula above), so 86 px/s of
	 * drag reaches the 8% clamp. Swipe is half as sensitive (trackpads report many px). */
	dragMsPerPx: (0.8 * 0.1 * 512 * 1000) / 44100,
	swipeMsPerPx: 0.25,
	/** Held-key bend, Mixxx kDefaultTemporaryRateChangeFine / Coarse (percent / 100). */
	holdFine: 0.02,
	holdCoarse: 0.04,
	/** HAND ON WHEEL (JOGWHEEL-01, the maintainer Sat 10 Oct 2026: "treat a held click as hand on wheel,
	 * ie any momentum dies when mouse stops moving"). While a pointer is held, no movement for
	 * this long reads as a resting hand and the bend is cut to exactly 0, no decay tail. 20 ms is
	 * one 60 Hz pointer frame plus margin, so a steady drag never reads as stopped between events. */
	handStillMs: 20
} as const;

export type JogBendConfig = { readonly [K in keyof typeof JOG_BEND]: number };

/** Mutable per-deck state. Create once per deck; every operation mutates in place. */
export interface JogBendState {
	/** Unclamped rate fraction at `atMs`. */
	level: number;
	/** Rate fraction the level relaxes toward (a held key), 0 when nothing is held. */
	drive: number;
	/** The instant `level` is true at (performance.now() domain, ms). */
	atMs: number;
}

export function createJogBendState(nowMs: number): JogBendState {
	_assertFinite('nowMs', nowMs);
	return { level: 0, drive: 0, atMs: nowMs };
}

function _assertFinite(name: string, value: number): void {
	if (!Number.isFinite(value))
		throw new RangeError(`jog bend: ${name} must be finite, got ${value}`);
}

function _assertMonotonic(state: JogBendState, tMs: number): void {
	_assertFinite('tMs', tMs);
	if (tMs < state.atMs) {
		throw new RangeError(
			`jog bend: time ran backwards (${tMs} < ${state.atMs}); use one monotonic clock`
		);
	}
}

/** Unclamped level at `tMs` (closed form, no mutation). */
export function levelAt(state: JogBendState, tMs: number, cfg: JogBendConfig = JOG_BEND): number {
	_assertMonotonic(state, tMs);
	const decay = Math.exp(-(tMs - state.atMs) / cfg.tauMs);
	return state.drive + (state.level - state.drive) * decay;
}

/** The bend to play at `tMs`: clamped, and exactly 0 once settled. */
export function bendAt(state: JogBendState, tMs: number, cfg: JogBendConfig = JOG_BEND): number {
	const level = levelAt(state, tMs, cfg);
	if (state.drive === 0 && Math.abs(level) < cfg.settleEpsilon) return 0;
	return Math.max(-cfg.maxBend, Math.min(cfg.maxBend, level));
}

/** True when the bend is exactly 0 now and nothing is held. */
export function isSettled(
	state: JogBendState,
	tMs: number,
	cfg: JogBendConfig = JOG_BEND
): boolean {
	return state.drive === 0 && bendAt(state, tMs, cfg) === 0;
}

/** Move the state's reference instant to `tMs` (in place). */
export function advanceTo(state: JogBendState, tMs: number, cfg: JogBendConfig = JOG_BEND): void {
	state.level = levelAt(state, tMs, cfg);
	state.atMs = tMs;
	if (state.drive === 0 && Math.abs(state.level) < cfg.settleEpsilon) state.level = 0;
}

/**
 * The DJ asked for `deltaMs` of phase displacement at `tMs` (positive = play
 * ahead / faster). Delivered as a decaying bend whose integral is `deltaMs`.
 * The level saturates at +-maxBend (anti-windup): a flick past the clamp is
 * not stored to play out later, which is what bounds the settle time. Returns
 * the displacement ACCEPTED (equal to `deltaMs` unless it saturated).
 */
export function pushDisplacement(
	state: JogBendState,
	deltaMs: number,
	tMs: number,
	cfg: JogBendConfig = JOG_BEND
): number {
	_assertFinite('deltaMs', deltaMs);
	advanceTo(state, tMs, cfg);
	const before = state.level;
	state.level = Math.max(-cfg.maxBend, Math.min(cfg.maxBend, before + deltaMs / cfg.tauMs));
	return (state.level - before) * cfg.tauMs;
}

/** Hold a constant bend (a key held down), or release it with 0. */
export function setDrive(
	state: JogBendState,
	drive: number,
	tMs: number,
	cfg: JogBendConfig = JOG_BEND
): void {
	_assertFinite('drive', drive);
	if (Math.abs(drive) > cfg.maxBend) {
		throw new RangeError(`jog bend: held bend ${drive} exceeds +-${cfg.maxBend}`);
	}
	advanceTo(state, tMs, cfg);
	state.drive = drive;
}

/**
 * Integral of the UNCLAMPED level from `fromMs` to `toMs` (ms of displacement),
 * closed form. For what the deck actually played, integrate the rates that
 * were SENT (`sentDisplacementMs`); this is what was asked.
 */
export function askedDisplacementMs(
	state: JogBendState,
	fromMs: number,
	toMs: number,
	cfg: JogBendConfig = JOG_BEND
): number {
	_assertMonotonic(state, fromMs);
	if (toMs < fromMs)
		throw new RangeError(`jog bend: interval runs backwards (${fromMs} -> ${toMs})`);
	const tau = cfg.tauMs;
	const a = Math.exp(-(fromMs - state.atMs) / tau);
	const b = Math.exp(-(toMs - state.atMs) / tau);
	return state.drive * (toMs - fromMs) + (state.level - state.drive) * tau * (a - b);
}

/**
 * Displacement the deck actually played (ms of wall clock relative to base)
 * from a piecewise-constant sequence of SENT bends: each `bend[i]` held from
 * `atMs[i]` to `atMs[i + 1]`, the last one until `untilMs`. Arrays are reused
 * by the caller; nothing allocates.
 */
export function sentDisplacementMs(
	atMs: ArrayLike<number>,
	bend: ArrayLike<number>,
	count: number,
	untilMs: number
): number {
	let total = 0;
	for (let i = 0; i < count; i += 1) {
		const end = i + 1 < count ? atMs[i + 1] : untilMs;
		if (end < atMs[i]) throw new RangeError(`jog bend: sent segment ${i} runs backwards`);
		total += bend[i] * (end - atMs[i]);
	}
	return total;
}

/**
 * Pioneer relative jog encoding (DDJ-FLX10 MIDI list E1 p.2, D3 JOG rows):
 * "Difference count value from previous operated", clockwise increases from
 * 65 (0x41), counter-clockwise decreases from 63 (0x3F), i.e. OFFSET-BINARY
 * around 64. NOT the two's-complement `decodeRelative` the browse encoder
 * uses: that would read one clockwise tick (0x41) as -63.
 */
export function decodeJogOffset64(raw: number): number {
	if (!Number.isInteger(raw) || raw < 0 || raw > 127) {
		throw new RangeError(`jog tick: raw value must be a 7-bit integer, got ${raw}`);
	}
	return raw - 64;
}

/**
 * How long to hold `holdBend` so a discrete nudge of `ms` (an agent's
 * `nudge --ms 5`, a keyboard tap) displaces the deck by exactly `ms`,
 * counting the spring-back tail (which adds holdBend x tauMs). An impulse
 * cannot do it: one impulse saturates at maxBend x tauMs = 1.44 ms.
 * Returns the hold in ms (0 when the tail alone covers it, with the bend to
 * use scaled down so the tail is exact). Sign of the result's bend follows `ms`.
 */
export function planNudgeHold(
	ms: number,
	holdBend: number,
	cfg: JogBendConfig = JOG_BEND
): { bend: number; holdMs: number } {
	_assertFinite('ms', ms);
	if (!(holdBend > 0) || holdBend > cfg.maxBend) {
		throw new RangeError(`jog bend: hold bend must be in (0, ${cfg.maxBend}], got ${holdBend}`);
	}
	const sign = Math.sign(ms);
	const size = Math.abs(ms);
	const tail = holdBend * cfg.tauMs;
	if (size <= tail) return { bend: (sign * size) / cfg.tauMs, holdMs: 0 };
	return { bend: sign * holdBend, holdMs: (size - tail) / holdBend };
}
